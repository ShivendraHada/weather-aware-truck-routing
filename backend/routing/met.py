"""MET Norway Locationforecast client: keyless fallback when Open-Meteo throttles a shared host IP.

MET returns one JSON per location (no batching), hourly for ~2.5 days and 6-hourly after that. We convert it to
the same hourly ``HourlySeries`` the rest of the app uses:

* wind / gusts: m/s -> mph, linearly interpolated between steps (gust falls back to the sustained wind);
* precipitation: ``next_1_hours`` mm/h, else ``next_6_hours`` / 6, else ``next_12_hours`` / 12 (held constant per step);
* rain vs snow is *derived* (MET reports total precipitation only): snow when the symbol says snow, sleet counts half,
  otherwise snow when the air temperature is <= 0 C and the symbol is not rain. Snow depth = liquid mm x 10 (10:1 ratio).
"""
from __future__ import annotations

import bisect
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from django.conf import settings

from .geo import interp_piecewise

logger = logging.getLogger(__name__)

MS_TO_MPH = 2.2369362921
MM_PER_INCH = 25.4
SNOW_LIQUID_RATIO = 10.0
SOURCE = "MET Norway"


class MetError(Exception):
    pass


def _precip_rate_and_symbol(data: dict) -> tuple[float, str]:
    for block, hours in (("next_1_hours", 1), ("next_6_hours", 6), ("next_12_hours", 12)):
        part = data.get(block)
        if part and "precipitation_amount" in part.get("details", {}):
            return part["details"]["precipitation_amount"] / hours, part.get("summary", {}).get("symbol_code", "")
    return 0.0, ""


def _snow_fraction(symbol: str, temp_c: float) -> float:
    if "snow" in symbol:
        return 1.0
    if "sleet" in symbol:
        return 0.5
    return 1.0 if temp_c <= 0.0 and "rain" not in symbol else 0.0


def parse_timeseries(timeseries: list[dict], start_ts: int, hours: int):
    """Hourly arrays (wind mph, gust mph, rain in/hr, snow in/hr) for ``hours`` hours from ``start_ts``."""
    from .weather import HourlySeries  # local import: weather imports this module lazily too

    if not timeseries:
        raise MetError("MET Norway returned no data.")
    times, wind, gust, temp, rate, symbol = [], [], [], [], [], []
    for step in timeseries:
        details = step["data"]["instant"]["details"]
        w = details.get("wind_speed", 0.0) * MS_TO_MPH
        times.append(datetime.fromisoformat(step["time"].replace("Z", "+00:00")).timestamp())
        wind.append(w)
        gust.append(max(w, details.get("wind_speed_of_gust", 0.0) * MS_TO_MPH))
        temp.append(details.get("air_temperature", 5.0))
        r, sym = _precip_rate_and_symbol(step["data"])
        rate.append(r)
        symbol.append(sym)

    out_wind, out_gust, out_rain, out_snow = [], [], [], []
    for h in range(hours):
        t = start_ts + 3600 * h
        i = max(0, bisect.bisect_right(times, t) - 1)  # precipitation is held constant per step
        snow_frac = _snow_fraction(symbol[i], interp_piecewise(times, temp, t))
        mm_per_h = rate[i]
        out_wind.append(interp_piecewise(times, wind, t))
        out_gust.append(interp_piecewise(times, gust, t))
        out_rain.append(mm_per_h * (1 - snow_frac) / MM_PER_INCH)
        out_snow.append(mm_per_h * snow_frac * SNOW_LIQUID_RATIO / MM_PER_INCH)
    return HourlySeries(start_ts, out_wind, out_gust, out_rain, out_snow, source=SOURCE)


def fetch_point(key: tuple[float, float], start_ts: int, hours: int):
    try:
        resp = requests.get(
            settings.MET_URL,
            params={"lat": f"{key[0]:.2f}", "lon": f"{key[1]:.2f}"},
            headers={"User-Agent": settings.UPSTREAM_USER_AGENT},
            timeout=settings.UPSTREAM_TIMEOUT_S,
        )
        resp.raise_for_status()
        return parse_timeseries(resp.json()["properties"]["timeseries"], start_ts, hours)
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise MetError(f"MET Norway unavailable ({exc})") from exc


def fetch_many(keys: list[tuple[float, float]], start_ts: int, hours: int) -> list:
    with ThreadPoolExecutor(max_workers=16  # MET allows 20 req/s) as pool:
        return list(pool.map(lambda k: fetch_point(k, start_ts, hours), keys))
