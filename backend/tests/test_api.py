import json
from datetime import datetime, timedelta, timezone

import pytest
import responses
from django.conf import settings
from rest_framework.test import APIClient

from routing import planner
from routing.osrm import NoRouteError, RoutingError
from routing.weather import RateLimitedError, WeatherError
from tests.conftest import DEPARTURE, storm_band

PLACE_A = {"lat": 41.8781, "lon": -87.6298, "label": "Chicago"}
PLACE_B = {"lat": 29.7604, "lon": -95.3698, "label": "Houston"}


def body(**over):
    data = {
        "origin": PLACE_A,
        "destination": PLACE_B,
        "departure": DEPARTURE.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "load_weight_lb": 35_000,
        "interval_miles": 25,
    }
    data.update(over)
    return data


@pytest.fixture
def client():
    return APIClient()


def post(client, path, **over):
    return client.post(path, data=json.dumps(body(**over)), content_type="application/json")


# --------------------------------------------------------------------------- happy paths


def test_health(client):
    r = client.get("/api/health/")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_plan_returns_three_routes_and_a_recommendation(client, install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=50, lon_lo=-98.5, lon_hi=-97.5))
    r = post(client, "/api/plan/")
    assert r.status_code == 200
    data = r.json()
    assert len(data["routes"]) == 3
    assert data["recommended_route_id"] == data["recommendation"]["route_id"] == data["recommendation"]["ranking"][0]
    assert sum(1 for x in data["routes"] if x["recommended"]) == 1
    assert data["weather_source"] and data["generated_at"]
    first = data["routes"][0]
    for key in ("path", "segments", "checkpoints", "miles_by_level", "avg_risk", "departure", "arrival", "via"):
        assert key in first
    assert set(first["miles_by_level"]) == {"low", "moderate", "high", "severe", "no_travel"}
    assert {"index", "eta", "wind_mph", "rain_in_hr", "snow_in_hr", "level", "reasons"} <= set(first["checkpoints"][0])


def test_options_are_passed_through(client, install, three_routes):
    install(three_routes)
    data = post(client, "/api/plan/", include_breaks=True, use_gusts=True).json()
    assert data["options"] == {"hos": True, "use_gusts": True}
    assert data["routes"][0]["duration_s"] >= data["routes"][0]["driving_s"]


def test_naive_departure_is_read_as_utc(client, install, three_routes):
    install(three_routes)
    naive = DEPARTURE.strftime("%Y-%m-%dT%H:%M:%S")
    r = post(client, "/api/plan/", departure=naive)
    assert r.status_code == 200 and r.json()["routes"][0]["departure"].endswith("Z")
    assert r.json()["routes"][0]["departure"] == DEPARTURE.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_non_utc_offset_is_normalised(client, install, three_routes):
    install(three_routes)
    local = DEPARTURE.astimezone(timezone(timedelta(hours=-6))).isoformat()
    r = post(client, "/api/plan/", departure=local)
    assert r.json()["routes"][0]["departure"] == DEPARTURE.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_heatmap_endpoint(client, install, three_routes):
    install(three_routes, storm_band(36, 44.5, wind=50, lon_lo=-130, lon_hi=-60))
    r = post(client, "/api/heatmap/", load_weight_lb=35_000)
    assert r.status_code == 200
    d = r.json()
    assert d["hours"] == 48 and len(d["points"][0]["level"]) == 49
    assert {p["level"][3] for p in d["points"]} == {4}


# --------------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "over,field",
    [
        ({"origin": {"lat": 120, "lon": 0}}, "origin"),
        ({"destination": {"lat": 10, "lon": 200}}, "destination"),
        ({"origin": {"lat": 10}}, "origin"),
        ({"load_weight_lb": -1}, "load_weight_lb"),
        ({"load_weight_lb": 500_000}, "load_weight_lb"),
        ({"load_weight_lb": "heavy"}, "load_weight_lb"),
        ({"interval_miles": 15}, "interval_miles"),
        ({"departure": "tomorrow-ish"}, "departure"),
        ({"departure": (datetime.now(timezone.utc) + timedelta(days=40)).isoformat()}, "departure"),
        ({"departure": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()}, "departure"),
    ],
)
def test_invalid_input_is_a_400_naming_the_field(client, over, field):
    r = post(client, "/api/plan/", **over)
    assert r.status_code == 400 and field in r.json()


def test_missing_fields_is_400(client):
    r = client.post("/api/plan/", data="{}", content_type="application/json")
    assert r.status_code == 400
    assert {"origin", "destination", "departure", "load_weight_lb"} <= set(r.json())


def test_interval_defaults_to_25(client, install, three_routes):
    install(three_routes)
    data = body()
    del data["interval_miles"]
    r = client.post("/api/plan/", data=json.dumps(data), content_type="application/json")
    assert r.json()["checkpoint_interval_mi"] == 25


def test_zero_load_is_allowed(client, install, three_routes):
    install(three_routes)
    assert post(client, "/api/plan/", load_weight_lb=0).status_code == 200


def test_get_not_allowed_on_plan(client):
    assert client.get("/api/plan/").status_code == 405


# --------------------------------------------------------------------------- upstream failures


@pytest.mark.parametrize(
    "exc,status",
    [(NoRouteError("No drivable route exists between those locations."), 422), (RoutingError("Routing service error"), 502), (WeatherError("Weather service unavailable"), 502), (RateLimitedError("slow down"), 503)],
)
def test_upstream_errors_map_to_clean_json(client, monkeypatch, exc, status):
    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(planner, "plan_trip", boom)
    monkeypatch.setattr(planner, "heatmap", boom)
    for path in ("/api/plan/", "/api/heatmap/"):
        r = post(client, path)
        assert r.status_code == status and r.json() == {"error": str(exc)}


# --------------------------------------------------------------------------- geocode endpoint


def photon_payload(*names):
    return {"features": [{"geometry": {"coordinates": [-104.98, 39.74]}, "properties": {"name": n, "state": "Colorado", "country": "United States"}} for n in names]}


@responses.activate
def test_geocode_uses_photon(client):
    responses.add(responses.GET, settings.PHOTON_URL, json=photon_payload("Denver"))
    r = client.get("/api/geocode/", {"q": "denver"})
    assert r.status_code == 200
    assert r.json()["results"] == [{"label": "Denver, Colorado, United States", "lat": 39.74, "lon": -104.98}]


@responses.activate
def test_geocode_falls_back_to_open_meteo_when_photon_fails(client):
    responses.add(responses.GET, settings.PHOTON_URL, status=403)
    responses.add(
        responses.GET,
        settings.OPEN_METEO_GEOCODING_URL,
        json={"results": [{"name": "New York", "admin1": "New York", "country": "United States", "latitude": 40.71, "longitude": -74.0}]},
    )
    r = client.get("/api/geocode/", {"q": "new york"})
    assert r.status_code == 200
    assert r.json()["results"][0] == {"label": "New York, United States", "lat": 40.71, "lon": -74.0}


@responses.activate
def test_geocode_502_when_all_providers_fail(client):
    responses.add(responses.GET, settings.PHOTON_URL, status=500)
    responses.add(responses.GET, settings.OPEN_METEO_GEOCODING_URL, status=500)
    r = client.get("/api/geocode/", {"q": "nowhere"})
    assert r.status_code == 502 and "lat,lon" in r.json()["error"]


def test_geocode_accepts_raw_coordinates_without_network(client):
    r = client.get("/api/geocode/", {"q": "39.7392, -104.9903"})
    assert r.json()["results"] == [{"label": "39.7392, -104.9903", "lat": 39.7392, "lon": -104.9903}]


def test_geocode_short_query_is_empty(client):
    assert client.get("/api/geocode/", {"q": "a"}).json() == {"results": []}
    assert client.get("/api/geocode/").json() == {"results": []}


@responses.activate
def test_geocode_results_are_cached(client):
    responses.add(responses.GET, settings.PHOTON_URL, json=photon_payload("Denver"))
    client.get("/api/geocode/", {"q": "Denver"})
    client.get("/api/geocode/", {"q": "denver"})
    assert len(responses.calls) == 1


def test_geocode_out_of_range_coordinates_fall_through_to_search(client, monkeypatch):
    from routing import geocode

    seen = []
    monkeypatch.setattr(geocode, "_photon", lambda q, n: seen.append(q) or [])
    client.get("/api/geocode/", {"q": "95.0, 10.0"})
    assert seen == ["95.0, 10.0"]


# --------------------------------------------------------------------------- SPA serving


def test_spa_index_served_for_unknown_paths(client, settings, tmp_path):
    (tmp_path / "index.html").write_text("<html>app</html>")
    settings.FRONTEND_DIST = tmp_path
    for path in ("/", "/some/client/route"):
        r = client.get(path)
        assert r.status_code == 200 and b"app" in b"".join(r.streaming_content)


def test_spa_missing_build_gives_helpful_404(client, settings, tmp_path):
    settings.FRONTEND_DIST = tmp_path / "nope"
    r = client.get("/")
    assert r.status_code == 404 and b"Frontend build not found" in r.content


def test_unknown_api_path_is_404_not_the_spa(client, settings, tmp_path):
    (tmp_path / "index.html").write_text("<html>app</html>")
    settings.FRONTEND_DIST = tmp_path
    assert client.get("/api/does-not-exist/").status_code == 404


# --------------------------------------------------------------------------- Open-Meteo fallback ranking


def om(name, admin1, cc, lat, lon):
    return {"name": name, "admin1": admin1, "country": "United States" if cc == "US" else "Elsewhere", "country_code": cc, "latitude": lat, "longitude": lon}


@pytest.mark.parametrize("query,expected_state", [("Newark NJ", "New Jersey"), ("Newark, NJ", "New Jersey"), ("newark, new jersey", "New Jersey"), ("Newark", None)])
def test_split_place_and_state(query, expected_state):
    from routing.geocode import split_place_and_state

    name, state = split_place_and_state(query)
    assert name.lower() == "newark" and state == expected_state


def test_split_handles_two_word_states_and_cities():
    from routing.geocode import split_place_and_state

    assert split_place_and_state("Salt Lake City UT") == ("Salt Lake City", "Utah")
    assert split_place_and_state("Charlotte North Carolina") == ("Charlotte", "North Carolina")
    assert split_place_and_state("Salt Lake City") == ("Salt Lake City", None)


@responses.activate
def test_fallback_prefers_us_and_requested_state(client):
    def cb(request):
        if "countryCode=US" in request.url:
            return (200, {}, json.dumps({"results": [om("Newark", "Delaware", "US", 39.6, -75.7), om("Newark", "New Jersey", "US", 40.73, -74.17)]}))
        return (200, {}, json.dumps({"results": [om("Newark", "England", "GB", 53.08, -0.8)]}))

    responses.add(responses.GET, settings.PHOTON_URL, status=403)
    responses.add_callback(responses.GET, settings.OPEN_METEO_GEOCODING_URL, callback=cb)
    results = client.get("/api/geocode/", {"q": "Newark NJ"}).json()["results"]
    assert [r["label"] for r in results] == [
        "Newark, New Jersey, United States",
        "Newark, Delaware, United States",
        "Newark, England, Elsewhere",
    ]
    assert all(set(r) == {"label", "lat", "lon"} for r in results)  # internal helper field never leaks


@responses.activate
def test_fallback_does_not_duplicate_us_hits_in_global_results(client):
    hit = om("Houston", "Texas", "US", 29.76, -95.37)
    responses.add(responses.GET, settings.PHOTON_URL, status=500)
    responses.add(responses.GET, settings.OPEN_METEO_GEOCODING_URL, json={"results": [hit]})
    assert len(client.get("/api/geocode/", {"q": "Houston"}).json()["results"]) == 1
