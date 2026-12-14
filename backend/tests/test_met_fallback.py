"""MET Norway parsing and the Open-Meteo -> MET fallback."""
import json
from datetime import datetime, timedelta, timezone

import pytest
import responses
from django.conf import settings
from django.core.cache import cache

from routing import met, weather
from routing.weather import WeatherError, fetch_series

NOW = datetime.now(timezone.utc)
START = NOW.replace(minute=0, second=0, microsecond=0)
START_TS = int(START.timestamp())
MS = met.MS_TO_MPH


def step(hour, wind=5.0, gust=None, temp=5.0, p1=None, p6=None, symbol="cloudy"):
    data = {"instant": {"details": {"wind_speed": wind, "air_temperature": temp}}}
    if gust is not None:
        data["instant"]["details"]["wind_speed_of_gust"] = gust
    if p1 is not None:
        data["next_1_hours"] = {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": p1}}
    if p6 is not None:
        data["next_6_hours"] = {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": p6}}
    return {"time": (START + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:%M:%SZ"), "data": data}


def parse(steps, hours=6):
    return met.parse_timeseries(steps, START_TS, hours)


# --------------------------------------------------------------------------- parsing


def test_wind_converted_from_ms_to_mph_and_interpolated():
    s = parse([step(0, wind=10.0), step(2, wind=20.0)], hours=3)
    assert s.wind_mph[0] == pytest.approx(10 * MS) and s.wind_mph[2] == pytest.approx(20 * MS)
    assert s.wind_mph[1] == pytest.approx(15 * MS)
    assert s.source == "MET Norway"


def test_gust_uses_reported_gust_else_sustained_wind():
    s = parse([step(0, wind=10, gust=22), step(1, wind=10)], hours=2)
    assert s.gust_mph[0] == pytest.approx(22 * MS)
    assert s.gust_mph[1] == pytest.approx(10 * MS)  # never below sustained wind
    assert all(g >= w for g, w in zip(s.gust_mph, s.wind_mph))


def test_rain_rate_from_hourly_amount():
    s = parse([step(0, p1=2.54, symbol="rain"), step(1, p1=0.0)], hours=2)
    assert s.rain_in_hr[0] == pytest.approx(0.1) and s.snow_in_hr[0] == 0
    assert s.rain_in_hr[1] == 0


def test_snow_when_symbol_says_snow_uses_10_to_1_ratio():
    s = parse([step(0, p1=2.54, temp=-3, symbol="heavysnow")], hours=1)
    assert s.snow_in_hr[0] == pytest.approx(1.0) and s.rain_in_hr[0] == 0  # 2.54 mm liquid -> 1 inch of snow


def test_cold_precipitation_without_rain_symbol_is_snow_and_warm_is_rain():
    cold = parse([step(0, p1=1.0, temp=-1, symbol="cloudy")], hours=1)
    warm = parse([step(0, p1=1.0, temp=4, symbol="cloudy")], hours=1)
    assert cold.snow_in_hr[0] > 0 and cold.rain_in_hr[0] == 0
    assert warm.rain_in_hr[0] > 0 and warm.snow_in_hr[0] == 0
    rainy_but_freezing = parse([step(0, p1=1.0, temp=-1, symbol="lightrain")], hours=1)
    assert rainy_but_freezing.rain_in_hr[0] > 0 and rainy_but_freezing.snow_in_hr[0] == 0


def test_sleet_counts_half_rain_half_snow():
    s = parse([step(0, p1=2.0, temp=0.5, symbol="sleet")], hours=1)
    assert s.rain_in_hr[0] > 0 and s.snow_in_hr[0] > 0


def test_six_hour_blocks_are_spread_per_hour_and_held_until_next_step():
    s = parse([step(0, p6=6.0, symbol="rain"), step(6, p6=0.0)], hours=8)
    assert all(r == pytest.approx(1.0 / 25.4) for r in s.rain_in_hr[:6])  # 6 mm over 6 h = 1 mm/h
    assert s.rain_in_hr[6] == 0


def test_times_before_first_step_clamp_and_empty_series_is_an_error():
    s = met.parse_timeseries([step(2, wind=10.0)], START_TS, 2)
    assert s.wind_mph[0] == pytest.approx(10 * MS)
    with pytest.raises(met.MetError):
        parse([])


# --------------------------------------------------------------------------- provider selection


def om_ok(n):
    loc = {"hourly": {"time": [START_TS + 3600 * h for h in range(6)], "wind_speed_10m": [9.0] * 6, "wind_gusts_10m": [12.0] * 6, "rain": [0.0] * 6, "snowfall": [0.0] * 6}}
    return [loc] * n if n > 1 else loc


def mock_met(wind=8.0):
    responses.add(
        responses.GET,
        settings.MET_URL,
        json={"properties": {"timeseries": [step(h, wind=wind) for h in range(0, 12)]}},
    )


@responses.activate
def test_auto_falls_back_to_met_when_open_meteo_rate_limits(settings, monkeypatch):
    settings.WEATHER_PROVIDER = "auto"
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=429)
    mock_met()
    out = fetch_series([(40.0, -100.0), (41.0, -100.0)], START, START + timedelta(hours=8))
    assert len(out) == 2 and out.provider == "MET Norway"
    om_calls = [c for c in responses.calls if settings.OPEN_METEO_URL in c.request.url]
    assert len(om_calls) == len(weather.FAST_RETRY_DELAYS) + 1  # quick retry only, no 30 s wait
    assert cache.get(weather.OM_BLOCKED_KEY)


@responses.activate
def test_after_a_block_later_requests_skip_open_meteo(settings):
    settings.WEATHER_PROVIDER = "auto"
    cache.set(weather.OM_BLOCKED_KEY, True, 60)
    mock_met()
    fetch_series([(40.0, -100.0)], START, START + timedelta(hours=8))
    assert all(settings.OPEN_METEO_URL not in c.request.url for c in responses.calls)


@responses.activate
def test_auto_uses_open_meteo_when_healthy(settings):
    settings.WEATHER_PROVIDER = "auto"
    responses.add(responses.GET, settings.OPEN_METEO_URL, json=om_ok(1))
    out = fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert out.provider == "Open-Meteo" and len(responses.calls) == 1


@responses.activate
def test_forced_met_provider(settings):
    settings.WEATHER_PROVIDER = "met"
    mock_met()
    assert fetch_series([(40.0, -100.0)], START, START + timedelta(hours=8)).provider == "MET Norway"


@responses.activate
def test_forced_open_meteo_does_not_fall_back(settings, monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=429)
    with pytest.raises(weather.RateLimitedError):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))


@responses.activate
def test_both_providers_down_is_a_clean_weather_error(settings, monkeypatch):
    settings.WEATHER_PROVIDER = "auto"
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=429)
    responses.add(responses.GET, settings.MET_URL, status=503)
    with pytest.raises(WeatherError, match="MET Norway unavailable"):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))


@responses.activate
def test_met_is_fetched_once_per_point_and_cached(settings):
    settings.WEATHER_PROVIDER = "met"
    mock_met()
    pts = [(40.0, -100.0), (40.001, -100.001), (41.0, -100.0)]  # first two share a grid cell
    fetch_series(pts, START, START + timedelta(hours=8))
    assert len(responses.calls) == 2
    fetch_series(pts, START, START + timedelta(hours=8))
    assert len(responses.calls) == 2


@responses.activate
def test_met_request_carries_identifying_user_agent_and_two_decimal_coords(settings):
    settings.WEATHER_PROVIDER = "met"
    mock_met()
    fetch_series([(40.0, -100.0)], START, START + timedelta(hours=8))
    req = responses.calls[0].request
    assert req.headers["User-Agent"] == settings.UPSTREAM_USER_AGENT
    assert "lat=40.00" in req.url and "lon=-100.00" in req.url
