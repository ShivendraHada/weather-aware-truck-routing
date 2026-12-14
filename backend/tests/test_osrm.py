import json

import pytest
import responses
from django.conf import settings

from routing import osrm
from routing.geo import METERS_PER_MILE, haversine_m, offset_point
from routing.osrm import NoRouteError, RoutingError

URL_RE = __import__("re").compile(settings.OSRM_BASE_URL + "/route/v1/driving/.*")


def encode_polyline6(points):
    out, prev_lat, prev_lon = [], 0, 0
    for lat, lon in points:
        ilat, ilon = round(lat * 1e6), round(lon * 1e6)
        for delta in (ilat - prev_lat, ilon - prev_lon):
            v = ~(delta << 1) if delta < 0 else delta << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev_lat, prev_lon = ilat, ilon
    return "".join(out)


def osrm_route(start, miles, speed_mph=60.0, ref="I-80", step_miles=50):
    """OSRM-shaped route payload for an east-bound straight road."""
    n = int(miles)
    pts = [offset_point(start, 90, i * METERS_PER_MILE) for i in range(n + 1)]
    steps = []
    remaining = miles
    while remaining > 0:
        d = min(step_miles, remaining)
        steps.append({"distance": d * METERS_PER_MILE, "duration": d / speed_mph * 3600, "name": "x", "ref": ref})
        remaining -= d
    return {
        "geometry": encode_polyline6(pts),
        "distance": miles * METERS_PER_MILE,
        "duration": miles / speed_mph * 3600,
        "legs": [{"steps": steps}],
    }


A, B = (40.0, -100.0), (40.0, -94.0)  # ~270 miles apart


def ok(*routes):
    return {"code": "Ok", "routes": list(routes)}


@responses.activate
def test_parse_route_basics_and_road_names():
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270, ref="I-80")))
    routes = osrm.get_routes(A, B, count=1)
    r = routes[0]
    assert r.distance_mi == pytest.approx(270, rel=0.001)
    assert r.duration_s == pytest.approx(270 / 60 * 3600, rel=0.001)
    assert r.via == "I-80"
    assert r.knot_dist_m[0] == 0 and r.knot_time_s[0] == 0
    assert len(r.path.points) < 270  # simplified (collinear points dropped)


@responses.activate
def test_truck_speed_cap_slows_fast_steps():
    # 100 mph car speed -> capped to 62 mph (100 km/h)
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270, speed_mph=100)))
    r = osrm.get_routes(A, B, count=1)[0]
    cap_mph = osrm.TRUCK_MAX_SPEED_MS * 3600 / METERS_PER_MILE
    assert 270 / r.duration_s * 3600 == pytest.approx(cap_mph, rel=0.01)


@responses.activate
def test_slow_steps_are_not_sped_up():
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270, speed_mph=30)))
    r = osrm.get_routes(A, B, count=1)[0]
    assert r.duration_s == pytest.approx(270 / 30 * 3600, rel=0.001)


@responses.activate
def test_distinct_alternatives_are_kept_and_sorted_fastest_first():
    far = offset_point(A, 0, 40_000)  # 40 km north: clearly a different corridor
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270, 50), osrm_route(far, 270, 60)))
    routes = osrm.get_routes(A, B, count=2)
    assert len(routes) == 2
    assert routes[0].duration_s < routes[1].duration_s


@responses.activate
def test_near_identical_routes_are_collapsed_and_via_fallback_cannot_add_duplicates():
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270), osrm_route(A, 270, 59)))
    routes = osrm.get_routes(A, B, count=3)
    assert len(routes) == 1


@responses.activate
def test_via_waypoints_supply_missing_alternatives():
    far = offset_point(A, 0, 40_000)

    def cb(request):
        if "alternatives=3" in request.url:
            return (200, {}, json.dumps(ok(osrm_route(A, 270))))
        return (200, {}, json.dumps(ok(osrm_route(far, 275, 58))))  # every via query returns the same detour

    responses.add_callback(responses.GET, URL_RE, callback=cb)
    routes = osrm.get_routes(A, B, count=3)
    assert len(routes) == 2  # base + one distinct detour; later identical detours are rejected
    assert routes[0].duration_s <= routes[1].duration_s


@responses.activate
def test_overlong_detours_are_rejected():
    far = offset_point(A, 0, 40_000)

    def cb(request):
        if "alternatives=3" in request.url:
            return (200, {}, json.dumps(ok(osrm_route(A, 270, 60))))
        return (200, {}, json.dumps(ok(osrm_route(far, 270, 20))))  # 3x slower

    responses.add_callback(responses.GET, URL_RE, callback=cb)
    assert len(osrm.get_routes(A, B, count=3)) == 1


@responses.activate
def test_failed_via_queries_are_ignored():
    def cb(request):
        if "alternatives=3" in request.url:
            return (200, {}, json.dumps(ok(osrm_route(A, 270))))
        return (500, {}, "{}")

    responses.add_callback(responses.GET, URL_RE, callback=cb)
    assert len(osrm.get_routes(A, B, count=3)) == 1


@responses.activate
def test_no_route_is_a_client_error():
    responses.add(responses.GET, URL_RE, json={"code": "NoRoute", "message": "x"})
    with pytest.raises(NoRouteError):
        osrm.get_routes(A, B)


@responses.activate
def test_no_segment_is_a_client_error():
    responses.add(responses.GET, URL_RE, json={"code": "NoSegment"})
    with pytest.raises(NoRouteError, match="far from any road"):
        osrm.get_routes(A, B)


@responses.activate
def test_upstream_5xx_is_a_server_error_not_a_client_error():
    responses.add(responses.GET, URL_RE, status=503)
    with pytest.raises(RoutingError) as exc:
        osrm.get_routes(A, B)
    assert not isinstance(exc.value, NoRouteError)


def test_same_place_rejected_without_network():
    with pytest.raises(NoRouteError, match="same place"):
        osrm.get_routes(A, offset_point(A, 0, 100))
    assert haversine_m(A, offset_point(A, 0, 100)) < 500


@responses.activate
def test_routes_are_cached():
    responses.add(responses.GET, URL_RE, json=ok(osrm_route(A, 270)))
    osrm.get_routes(A, B, count=1)
    osrm.get_routes(A, B, count=1)
    assert len(responses.calls) == 1
