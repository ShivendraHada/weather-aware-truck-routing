"""Hourly forecast client (Open-Meteo, no API key).

* Wind: ``wind_speed_10m`` in mph (sustained); ``wind_gusts_10m`` is also kept for the optional "use gusts" mode.
* Rain: ``rain`` mm over the preceding hour -> in/hr.
* Snow: ``snowfall`` cm of fresh snow over the preceding hour -> in/hr.

Locations are rounded to 0.01 deg (~0.7 mi, finer than the model grid) so nearby
requests share cache entries. Values between forecast hours are linearly
interpolated, which keeps ETA-based sampling continuous instead of stair-stepped.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import NamedTuple
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

MM_PER_INCH = 25.4
CM_PER_INCH = 2.54
BATCH_SIZE = 100
FORECAST_CACHE_SECONDS = 30 * 60
# Waits between attempts (seconds). Total ~32 s: long enough to outlast a per-minute quota window.
RETRY_DELAYS = (2, 5, 10, 15)
MAX_FORECAST_DAYS_AHEAD = 15  # Open-Meteo serves today + 15 days
MAX_PAST_DAYS = 2

PointKey = tuple[float, float]


class WeatherError(Exception):
    """Weather provider unavailable or returned unusable data."""


class RateLimitedError(WeatherError):
    """Provider kept answering HTTP 429 after retries (shared free-tier quota exhausted)."""


GRID_DEG = 0.05  # ~3.5 mi; finer than the forecast models' own grid (0.025-0.1 deg), so no real accuracy is lost


def point_key(lat: float, lon: float) -> PointKey:
    """Snap to a 0.05 deg grid so near-identical points share one request and one cache entry."""
    return (round(round(lat / GRID_DEG) * GRID_DEG, 2), round(round(lon / GRID_DEG) * GRID_DEG, 2))


class Sample(NamedTuple):
    """Interpolated weather at one place and time."""

    wind_mph: float  # sustained 10 m wind
    gust_mph: float
    rain_in_hr: float
    snow_in_hr: float
    clamped: bool  # requested time was outside the forecast window

    def wind(self, use_gusts: bool) -> float:
        return max(self.wind_mph, self.gust_mph) if use_gusts else self.wind_mph


@dataclass
class HourlySeries:
    start_ts: int  # unix seconds of first hourly value (on the hour, UTC)
    wind_mph: list[float]
    gust_mph: list[float]
    rain_in_hr: list[float]
    snow_in_hr: list[float]
    source: str = "Open-Meteo"

    @property
    def end_ts(self) -> int:
        return self.start_ts + 3600 * (len(self.wind_mph) - 1)

    def index_for(self, ts: float) -> tuple[int, float, bool]:
        """(lower index, fraction toward the next hour, clamped?) for a unix time."""
        n = len(self.wind_mph)
        pos = (ts - self.start_ts) / 3600.0
        if pos <= 0:
            return 0, 0.0, pos < -1e-6
        if pos >= n - 1:
            return n - 1, 0.0, pos > n - 1 + 1e-6
        i = int(pos)
        return i, pos - i, False

    def at(self, ts: float) -> Sample:
        """Interpolated weather at unix time ``ts``."""
        i, frac, clamped = self.index_for(ts)
        j = min(i + 1, len(self.wind_mph) - 1)

        def lerp(arr: list[float]) -> float:
            return arr[i] + (arr[j] - arr[i]) * frac

        return Sample(lerp(self.wind_mph), lerp(self.gust_mph), lerp(self.rain_in_hr), lerp(self.snow_in_hr), clamped)


def forecast_window_ok(start: datetime, end: datetime, now: datetime | None = None) -> str | None:
    """Return an error message if the requested window is outside what we can fetch."""
    now = now or datetime.now(timezone.utc)
    if start.date() < (now - timedelta(days=MAX_PAST_DAYS)).date():
        return f"Departure is too far in the past (limit {MAX_PAST_DAYS} days)."
    if start.date() > (now + timedelta(days=MAX_FORECAST_DAYS_AHEAD)).date():
        return f"Departure is beyond the {MAX_FORECAST_DAYS_AHEAD}-day forecast horizon."
    return None


def _clamp_end(end: datetime, now: datetime) -> datetime:
    limit = (now + timedelta(days=MAX_FORECAST_DAYS_AHEAD)).replace(hour=23, minute=0, second=0, microsecond=0)
    return min(end, limit)


def _request_batch(
    keys: list[PointKey], start_date: str, end_date: str, delays: tuple[float, ...] = RETRY_DELAYS
) -> list[HourlySeries]:
    params = {
        "latitude": ",".join(f"{lat:.2f}" for lat, _ in keys),
        "longitude": ",".join(f"{lon:.2f}" for _, lon in keys),
        "hourly": "wind_speed_10m,wind_gusts_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "timezone": "GMT",
        "timeformat": "unixtime",
        "start_date": start_date,
        "end_date": end_date,
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY
    last_err, last_status = "unknown error", 0
    for attempt in range(len(delays) + 1):
        try:
            resp = requests.get(
                settings.OPEN_METEO_URL,
                params=params,
                headers={"User-Agent": settings.UPSTREAM_USER_AGENT},
                timeout=settings.UPSTREAM_TIMEOUT_S,
            )
        except requests.RequestException as exc:
            last_err = str(exc)
        else:
            if resp.status_code == 200:
                payload = resp.json()
                items = payload if isinstance(payload, list) else [payload]
                if len(items) != len(keys):
                    raise WeatherError("Weather provider returned an unexpected number of locations.")
                return [_parse_location(item) for item in items]
            last_err, last_status = f"HTTP {resp.status_code}", resp.status_code
            if resp.status_code not in (429, 500, 502, 503, 504):
                try:
                    last_err += f": {resp.json().get('reason', '')}"
                except ValueError:
                    pass
                break
        if attempt < len(delays):
            time.sleep(delays[attempt])
    if last_status == 429:
        raise RateLimitedError(
            "The weather provider is rate-limiting this server right now. "
            "Wait a minute and try again, or choose a larger checkpoint spacing."
        )
    raise WeatherError(f"Weather service unavailable ({last_err}).")


def _parse_location(item: dict) -> HourlySeries:
    hourly = item.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        raise WeatherError("Weather provider returned no hourly data.")

    def clean(values: list, convert) -> list[float]:
        return [convert(v) if v is not None else 0.0 for v in values]

    return HourlySeries(
        start_ts=int(times[0]),
        wind_mph=clean(hourly["wind_speed_10m"], float),
        gust_mph=clean(hourly["wind_gusts_10m"], float),
        rain_in_hr=clean(hourly["rain"], lambda v: v / MM_PER_INCH),
        snow_in_hr=clean(hourly["snowfall"], lambda v: v / CM_PER_INCH),
    )


class SeriesMap(dict):
    """{point key: HourlySeries} that also says which provider(s) the data came from."""

    @property
    def provider(self) -> str:
        names = sorted({v.source for v in self.values()})
        return " + ".join(names) if names else "Open-Meteo"


OM_BLOCKED_KEY = "wx:open-meteo-blocked"
OM_BLOCKED_SECONDS = 5 * 60
FAST_RETRY_DELAYS = (1.0,)  # when a fallback exists, don't burn 30 s waiting on a throttled provider


def _fetch_missing(missing: list[PointKey], start: datetime, end: datetime, start_date: str, end_date: str) -> list[HourlySeries]:
    """Fetch forecasts for ``missing`` points: Open-Meteo first, MET Norway if it is throttling us."""
    from . import met

    mode = settings.WEATHER_PROVIDER  # "auto" | "open-meteo" | "met"
    start_ts = int(start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0).timestamp())
    hours = int((end - start).total_seconds() // 3600) + 3

    def via_met() -> list[HourlySeries]:
        try:
            return met.fetch_many(missing, start_ts, hours)
        except met.MetError as exc:
            raise WeatherError(str(exc)) from exc

    if mode == "met" or (mode == "auto" and cache.get(OM_BLOCKED_KEY)):
        return via_met()

    delays = RETRY_DELAYS if mode == "open-meteo" else FAST_RETRY_DELAYS
    batches = [missing[i : i + BATCH_SIZE] for i in range(0, len(missing), BATCH_SIZE)]
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            chunks = list(pool.map(lambda b: _request_batch(b, start_date, end_date, delays), batches))
        return [series for chunk in chunks for series in chunk]
    except WeatherError as exc:
        if mode != "auto":
            raise
        logger.warning("Open-Meteo failed (%s); falling back to MET Norway", exc)
        cache.set(OM_BLOCKED_KEY, True, OM_BLOCKED_SECONDS)  # later requests skip straight to the fallback
        return via_met()


def fetch_series(points: list[tuple[float, float]], start: datetime, end: datetime) -> SeriesMap:
    """Hourly series for every distinct (grid-snapped) point covering ``start``..``end`` (UTC)."""
    now = datetime.now(timezone.utc)
    end = _clamp_end(end, now)
    start_date, end_date = start.astimezone(timezone.utc).date().isoformat(), end.astimezone(timezone.utc).date().isoformat()
    keys = list(dict.fromkeys(point_key(lat, lon) for lat, lon in points))

    def ckey(key: PointKey) -> str:
        return f"wx2:{key[0]}:{key[1]}:{start_date}:{end_date}"

    result = SeriesMap()
    missing: list[PointKey] = []
    for key in keys:
        hit = cache.get(ckey(key))
        if hit is not None:
            result[key] = hit
        else:
            missing.append(key)

    if missing:
        for key, series in zip(missing, _fetch_missing(missing, start, end, start_date, end_date)):
            result[key] = series
            cache.set(ckey(key), series, FORECAST_CACHE_SECONDS)
    return result
