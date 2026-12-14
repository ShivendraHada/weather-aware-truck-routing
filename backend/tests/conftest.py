"""Shared fixtures: synthetic routes and weather so tests never touch the network."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from django.core.cache import cache

from routing import osrm, planner, weather
from routing.geo import METERS_PER_MILE, Polyline, offset_point
from routing.osrm import RouteGeometry
from routing.weather import HourlySeries, point_key

# Fixed "now" far enough ahead that forecast-window validation always passes.
DEPARTURE = (datetime.now(timezone.utc) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)


@pytest.fixture(autouse=True)
def _pin_weather_provider(settings):
    """Unit tests exercise one provider at a time; fallback tests opt in with settings.WEATHER_PROVIDER = "auto"."""
    settings.WEATHER_PROVIDER = "open-meteo"


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def straight_route(start_lat: float, start_lon: float, miles: float, mph: float = 60.0, via: str = "I-TEST") -> RouteGeometry:
    """An east-bound straight road, 1 vertex per mile, constant speed."""
    n = int(miles)
    points = [offset_point((start_lat, start_lon), 90, i * METERS_PER_MILE) for i in range(n + 1)]
    total_m = miles * METERS_PER_MILE
    path = Polyline(points, total_m=total_m)
    duration = miles / mph * 3600
    return RouteGeometry(
        path=path, distance_m=total_m, knot_dist_m=[0.0, total_m], knot_time_s=[0.0, duration], duration_s=duration, via=via
    )


def make_series(storm, start: datetime, end: datetime, points) -> dict:
    """Hourly series for every point; ``storm(lat, lon, ts) -> (wind, gust, rain_in, snow_in)``."""
    start_ts = int(start.replace(minute=0, second=0, microsecond=0).timestamp())
    hours = int((end - start).total_seconds() // 3600) + 2
    out = {}
    for lat, lon in points:
        key = point_key(lat, lon)
        rows = [storm(key[0], key[1], start_ts + 3600 * h) for h in range(hours)]
        out[key] = HourlySeries(start_ts, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows])
    return out


CALM = lambda lat, lon, ts: (5.0, 8.0, 0.0, 0.0)  # noqa: E731


@pytest.fixture
def install(monkeypatch):
    """install(routes, storm) patches routing + weather providers used by the planner."""

    def _install(routes, storm=CALM):
        monkeypatch.setattr(osrm, "get_routes", lambda o, d, count=3: routes)
        monkeypatch.setattr(planner.osrm, "get_routes", lambda o, d, count=3: routes)
        monkeypatch.setattr(planner, "fetch_series", lambda pts, s, e: make_series(storm, s, e, pts))

    return _install


@pytest.fixture
def three_routes():
    """A fast northern-middle route, a slower north route and a slower south route, all ~300 miles."""
    return [
        straight_route(40.0, -100.0, 300, mph=60, via="I-A"),  # 5.0 h, lat 40.0 (fastest)
        straight_route(41.0, -100.0, 310, mph=55, via="I-B"),  # ~5.6 h, lat 41.0
        straight_route(39.0, -100.0, 320, mph=55, via="I-C"),  # ~5.8 h, lat 39.0
    ]


def storm_band(lat_lo, lat_hi, lon_lo, lon_hi, wind=0.0, gust=None, rain=0.0, snow=0.0, t_from=None, t_to=None):
    """Weather that is calm everywhere except one box (optionally only within a time window)."""

    def fn(lat, lon, ts):
        inside = lat_lo <= lat <= lat_hi and lon_lo <= lon <= lon_hi
        timed = (t_from is None or ts >= t_from) and (t_to is None or ts <= t_to)
        if inside and timed:
            return (wind, gust if gust is not None else wind, rain, snow)
        return (5.0, 8.0, 0.0, 0.0)

    return fn
