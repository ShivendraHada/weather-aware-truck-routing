from datetime import datetime, timedelta, timezone

import pytest
import responses
from django.conf import settings

from routing import weather
from routing.weather import HourlySeries, Sample, WeatherError, fetch_series, forecast_window_ok, point_key

NOW = datetime.now(timezone.utc)
START = NOW.replace(minute=0, second=0, microsecond=0)
START_TS = int(START.timestamp())


def location(hours=6, wind=10.0, gust=15.0, rain_mm=0.0, snow_cm=0.0, wind_values=None):
    times = [START_TS + 3600 * h for h in range(hours)]
    return {
        "hourly": {
            "time": times,
            "wind_speed_10m": wind_values or [wind] * hours,
            "wind_gusts_10m": [gust] * hours,
            "rain": [rain_mm] * hours,
            "snowfall": [snow_cm] * hours,
        }
    }


def mock_provider(builder=None):
    """Register a fake Open-Meteo that returns one location per requested latitude."""
    seen = []

    def cb(request):
        n = len(request.params["latitude"].split(","))
        seen.append(n)
        items = [(builder or location)() for _ in range(n)]
        return (200, {}, __import__("json").dumps(items if n > 1 else items[0]))

    responses.add_callback(responses.GET, settings.OPEN_METEO_URL, callback=cb, content_type="application/json")
    return seen


# --------------------------------------------------------------------------- pure series maths


def series(winds, gusts=None):
    n = len(winds)
    return HourlySeries(START_TS, winds, gusts or winds, [0.0] * n, [0.0] * n)


def test_interpolates_linearly_between_hours():
    s = series([10.0, 30.0])
    assert s.at(START_TS + 1800).wind_mph == pytest.approx(20.0)
    assert s.at(START_TS + 900).wind_mph == pytest.approx(15.0)
    assert s.at(START_TS).wind_mph == 10.0


def test_clamps_outside_window_and_flags_it():
    s = series([10.0, 30.0, 50.0])
    before, after = s.at(START_TS - 7200), s.at(START_TS + 5 * 3600)
    assert before.wind_mph == 10.0 and before.clamped
    assert after.wind_mph == 50.0 and after.clamped
    assert not s.at(START_TS + 2 * 3600).clamped  # exactly the last hour is inside


def test_sample_wind_basis():
    smp = Sample(wind_mph=20, gust_mph=48, rain_in_hr=0, snow_in_hr=0, clamped=False)
    assert smp.wind(False) == 20
    assert smp.wind(True) == 48


def test_point_key_snaps_to_a_0_05_degree_grid():
    assert point_key(40.1234, -100.9876) == point_key(40.1049, -101.0149) == (40.1, -101.0)
    assert point_key(40.1234, -100.9876) != point_key(40.1334, -100.9876)  # next cell over


def test_forecast_window_validation():
    assert forecast_window_ok(NOW + timedelta(days=1), NOW) is None
    assert "past" in forecast_window_ok(NOW - timedelta(days=5), NOW)
    assert "horizon" in forecast_window_ok(NOW + timedelta(days=40), NOW)


# --------------------------------------------------------------------------- provider client


@responses.activate
def test_unit_conversion_mm_and_cm_to_inches():
    mock_provider(lambda: location(rain_mm=2.54, snow_cm=2.54, wind=33.0))
    series_map = fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    smp = series_map[(40.0, -100.0)].at(START_TS)
    assert smp.rain_in_hr == pytest.approx(0.1)  # 2.54 mm = 0.1 in
    assert smp.snow_in_hr == pytest.approx(1.0)  # 2.54 cm = 1 in
    assert smp.wind_mph == 33.0 and smp.gust_mph == 15.0


@responses.activate
def test_null_values_become_zero():
    def builder():
        loc = location(hours=3)
        loc["hourly"]["rain"] = [None, 2.54, None]
        loc["hourly"]["wind_speed_10m"] = [None, 5.0, 5.0]
        return loc

    mock_provider(builder)
    s = fetch_series([(40.0, -100.0)], START, START + timedelta(hours=2))[(40.0, -100.0)]
    assert s.rain_in_hr[0] == 0.0 and s.wind_mph[0] == 0.0


@responses.activate
def test_single_location_dict_and_batches_over_100_are_split():
    seen = mock_provider()
    pts = [(30.0 + i * 0.05, -100.0) for i in range(230)]
    result = fetch_series(pts, START, START + timedelta(hours=5))
    assert len(result) == 230
    assert sorted(seen) == [30, 100, 100]


@responses.activate
def test_duplicate_and_nearby_points_are_requested_once():
    seen = mock_provider()
    fetch_series([(40.001, -100.001), (40.002, -100.002), (40.0, -100.0)], START, START + timedelta(hours=5))
    assert seen == [1]


@responses.activate
def test_results_are_cached():
    mock_provider()
    fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert len(responses.calls) == 1


@responses.activate
def test_retries_on_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=429, json={"reason": "slow down"})
    mock_provider()
    out = fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert (40.0, -100.0) in out and len(responses.calls) == 2


@responses.activate
def test_gives_up_after_repeated_server_errors(monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=503)
    with pytest.raises(WeatherError, match="503"):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert len(responses.calls) == len(weather.RETRY_DELAYS) + 1


@responses.activate
def test_persistent_429_raises_rate_limited_with_helpful_message(monkeypatch):
    slept = []
    monkeypatch.setattr(weather.time, "sleep", slept.append)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=429, json={"reason": "Minutely API request limit exceeded"})
    with pytest.raises(weather.RateLimitedError, match="rate-limiting"):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert slept == list(weather.RETRY_DELAYS)  # waited out a full quota window before giving up


@responses.activate
def test_api_key_is_sent_when_configured(settings):
    settings.OPEN_METEO_API_KEY = "secret"
    mock_provider()
    fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert "apikey=secret" in responses.calls[0].request.url


@responses.activate
def test_client_error_is_not_retried(monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    responses.add(responses.GET, settings.OPEN_METEO_URL, status=400, json={"reason": "bad dates"})
    with pytest.raises(WeatherError, match="bad dates"):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
    assert len(responses.calls) == 1


@responses.activate
def test_wrong_number_of_locations_is_an_error():
    responses.add(responses.GET, settings.OPEN_METEO_URL, json=[location()])
    with pytest.raises(WeatherError, match="unexpected"):
        fetch_series([(40.0, -100.0), (41.0, -100.0)], START, START + timedelta(hours=5))


@responses.activate
def test_empty_hourly_is_an_error():
    responses.add(responses.GET, settings.OPEN_METEO_URL, json={"hourly": {"time": []}})
    with pytest.raises(WeatherError, match="no hourly"):
        fetch_series([(40.0, -100.0)], START, START + timedelta(hours=5))
