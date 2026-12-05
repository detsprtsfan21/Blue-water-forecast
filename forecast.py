from datetime import datetime, timezone
import json
import math
from pathlib import Path
import urllib.request

LAT, LON = 42.99, -82.58
HEADERS = {"User-Agent": "BlueWaterAreaForecast/1.0 (personal-48049)"}
EARTH_R_M = 6371000.0 * (4.0 / 3.0)

RADARS = [
    {
        "id": "CASET",
        "name": "Exeter, ON (ECCC S-Band)",
        "lat": 43.37243,
        "lon": -81.38070,
        "elev_m": 300.0,
        "tilt_deg": 0.4,
        "terrain_penalty_m": 0.0,
        "url": "https://weather.gc.ca/radar/index_e.html?id=CASET",
    },
    {
        "id": "KDTX",
        "name": "White Lake, MI (NWS WSR-88D)",
        "lat": 42.6999,
        "lon": -83.4718,
        "elev_m": 327.0,
        "tilt_deg": 0.5,
        "terrain_penalty_m": 180.0,
        "url": "https://radar.weather.gov/station/kdtx/standard",
    },
]


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * 6371.0 * math.asin(math.sqrt(a))


def rank_radars(lat: float, lon: float) -> list[dict]:
    ranked = []
    for s in RADARS:
        dist_km = haversine_km(lat, lon, s["lat"], s["lon"])
        r_m = dist_km * 1000.0
        beam_m = s["elev_m"] + r_m * math.sin(math.radians(s["tilt_deg"])) + (r_m ** 2) / (2.0 * EARTH_R_M)
        ranked.append({
            "id": s["id"],
            "name": s["name"],
            "distance_km": round(dist_km, 1),
            "beam_msl_m": round(beam_m, 1),
            "effective_score_m": round(beam_m + s["terrain_penalty_m"], 1),
            "url": s["url"],
        })
    return sorted(ranked, key=lambda x: x["effective_score_m"])


def check_lake_huron_fetch(wind_deg: float | None) -> dict:
    if wind_deg is None:
        return {"active": False, "wind_deg": None, "note": "Wind direction unavailable."}
    deg = wind_deg % 360.0
    active = deg >= 330.0 or deg <= 70.0
    note = (
        f"NNW–ENE fetch active ({deg:.0f}°): watch for Lake Huron bands, squalls, or marine stratus pushing into 48049."
        if active
        else f"Wind {deg:.0f}° is outside the 330°–070° Lake Huron fetch corridor."
    )
    return {"active": active, "wind_deg": round(deg), "note": note}


def main() -> None:
    project_dir = Path(__file__).resolve().parent

    alerts = []
    try:
        data = fetch_json(f"https://api.weather.gov/alerts/active?point={LAT},{LON}")
        alerts = [
            {"event": f["properties"].get("event"), "headline": f["properties"].get("headline")}
            for f in data.get("features", [])
        ]
    except Exception as exc:
        alerts = [{"event": "NWS Fetch Warning", "headline": str(exc)}]

    models = {}
    try:
        om_url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max,wind_direction_10m_dominant"
            "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch"
            "&forecast_days=10&timezone=America/Detroit"
            "&models=gfs_seamless,ecmwf_ifs025,gem_seamless"
        )
        models = fetch_json(om_url).get("daily", {})
    except Exception as exc:
        models = {"error": str(exc)}

    dates = models.get("time", [])
    gfs_hi = models.get("temperature_2m_max_gfs_seamless", [])
    ec_hi = models.get("temperature_2m_max_ecmwf_ifs025", [])
    gem_hi = models.get("temperature_2m_max_gem_seamless", [])
    gfs_lo = models.get("temperature_2m_min_gfs_seamless", [])
    wind_dir = models.get("wind_direction_10m_dominant_gfs_seamless", [None])[0]
    wind_spd = models.get("wind_speed_10m_max_gfs_seamless", [None])[0]

    days = []
    spreads = []
    for i, d in enumerate(dates):
        vals = [v for v in [
            gfs_hi[i] if i < len(gfs_hi) else None,
            ec_hi[i] if i < len(ec_hi) else None,
            gem_hi[i] if i < len(gem_hi) else None,
        ] if v is not None]
        spread = round(max(vals) - min(vals), 1) if len(vals) >= 2 else 0.0
        spreads.append(spread)
        days.append({
            "date": d,
            "gfs_high": gfs_hi[i] if i < len(gfs_hi) else None,
            "ecmwf_high": ec_hi[i] if i < len(ec_hi) else None,
            "gem_high": gem_hi[i] if i < len(gem_hi) else None,
            "low_f": gfs_lo[i] if i < len(gfs_lo) else None,
            "spread_f": spread,
        })

    def conf(s: list[float]) -> str:
        if not s:
            return "Unknown"
        avg = sum(s) / len(s)
        return "High" if avg <= 3.0 else ("Medium" if avg <= 6.0 else "Low")

    out = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "location": "48049 — Ruby / North Street, St. Clair County, MI",
        "confidence": {"days_1_3": conf(spreads[:3]), "days_4_10": conf(spreads[3:])},
        "alerts": alerts,
        "radars": rank_radars(LAT, LON),
        "lake_huron_fetch": check_lake_huron_fetch(wind_dir),
        "today_max_wind_mph": wind_spd,
        "days": days,
    }

    docs_dir = project_dir / "docs"
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "forecast.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
