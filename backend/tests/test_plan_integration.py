"""End-to-end planner tests with synthetic routes and forced weather (no network)."""
from datetime import timedelta

import pytest

from routing import planner, weather
from routing.weather import HourlySeries
from tests.conftest import CALM, DEPARTURE, make_series, storm_band, straight_route

O = D = (40.0, -100.0)  # ignored: routes are injected
BOX = dict(lon_lo=-98.5, lon_hi=-97.5)  # ~53 miles of road, 79-132 miles east of the start
DEP_TS = DEPARTURE.timestamp()


def plan(load=20_000, interval=25, hos=False, gusts=False):
    return planner.plan_trip(O, D, DEPARTURE, load, interval, hos, gusts)


def by_id(result):
    return {r["id"]: r for r in result["routes"]}


# --------------------------------------------------------------------------- calm / structure


def test_calm_weather_everything_low_and_fastest_wins(install, three_routes):
    install(three_routes)
    res = plan()
    assert all(r["max_level"] == 0 and not r["blocked"] and r["avg_risk"] == 0 for r in res["routes"])
    assert res["recommended_route_id"] == "route-1"
    assert "travel time" in res["recommendation"]["reason"]
    assert res["warnings"] == []


def test_checkpoint_structure_is_consistent(install, three_routes):
    install(three_routes)
    for r in plan()["routes"]:
        cps = r["checkpoints"]
        assert cps[0]["distance_mi"] == 0 and cps[-1]["distance_mi"] == pytest.approx(r["distance_mi"], abs=0.1)
        assert [c["distance_mi"] for c in cps[1:-1]] == [25.0 * i for i in range(1, len(cps) - 1)]
        etas = [c["eta"] for c in cps]
        assert etas == sorted(etas) and etas[0] == r["departure"]
        assert sum(c["segment_miles"] for c in cps) == pytest.approx(r["distance_mi"], abs=0.1 * len(cps))
        assert sum(r["miles_by_level"].values()) == pytest.approx(r["distance_mi"], abs=0.1 * len(cps))
        # contiguous coloured segments tile the route
        segs = r["segments"]
        assert segs[0]["start_mi"] == 0 and segs[-1]["end_mi"] == pytest.approx(r["distance_mi"], abs=0.01)
        assert all(a["end_mi"] == b["start_mi"] for a, b in zip(segs, segs[1:]))
        assert all(len(s["path"]) >= 2 for s in segs)


@pytest.mark.parametrize("interval", [10, 25, 50])
def test_checkpoint_interval_is_honoured(install, three_routes, interval):
    install(three_routes)
    res = plan(interval=interval)
    assert res["checkpoint_interval_mi"] == interval
    assert res["routes"][0]["checkpoints"][1]["distance_mi"] == interval


def test_spacing_raised_only_for_enormous_trips(install):
    install([straight_route(40.0, -120.0, 3000)])
    res = plan(interval=10)
    assert res["checkpoint_interval_mi"] == 25
    assert any("raised from 10 to 25" in w for w in res["warnings"])
    install([straight_route(40.0, -120.0, 2000)])
    assert plan(interval=10)["checkpoint_interval_mi"] == 10


def test_fewer_than_three_routes_adds_warning(install):
    install([straight_route(40.0, -100.0, 200)])
    res = plan()
    assert len(res["routes"]) == 1
    assert any("Only 1 distinct" in w for w in res["warnings"])
    assert res["recommendation"]["reason"] == "Only one route was available."


# --------------------------------------------------------------------------- risk + recommendation


def test_storm_on_fastest_route_switches_recommendation(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=50, **BOX))
    res = plan(load=20_000)
    r = by_id(res)
    assert r["route-1"]["miles_by_level"]["severe"] > 0  # wind 50 mph, load <= 30,000 lb -> Severe
    assert r["route-1"]["max_level"] == 3 and not r["route-1"]["blocked"]
    assert r["route-2"]["max_level"] == r["route-3"]["max_level"] == 0
    assert res["recommended_route_id"] == "route-2"  # slower but clean; beats route-3 on time
    assert r["route-1"]["rank"] == 3 and r["route-2"]["recommended"] and not r["route-1"]["recommended"]
    assert "Severe miles" in res["recommendation"]["reason"]
    assert any(s["level"] == 3 for s in r["route-1"]["segments"])


def test_heavy_load_turns_the_same_wind_into_no_travel(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=50, **BOX))
    light, heavy = plan(load=20_000), plan(load=35_000)
    assert by_id(light)["route-1"]["max_level"] == 3 and not by_id(light)["route-1"]["blocked"]
    assert by_id(heavy)["route-1"]["max_level"] == 4 and by_id(heavy)["route-1"]["blocked"]
    assert by_id(heavy)["route-1"]["miles_by_level"]["no_travel"] > 0
    cp = next(c for c in by_id(heavy)["route-1"]["checkpoints"] if c["level"] == 4)
    assert any("35,000 lb" in reason for reason in cp["reasons"])


def test_load_rule_for_35_to_44_mph_wind(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=40, **BOX))
    assert by_id(plan(load=39_000))["route-1"]["max_level"] == 2  # High
    assert by_id(plan(load=41_000))["route-1"]["max_level"] == 3  # Severe


def test_no_travel_beats_severe_when_choosing(install, three_routes):
    # route-1 has No Travel (heavy load), route-2 has Severe-only weather -> route-2 must win even though slower
    def storm(lat, lon, ts):
        if 39.6 <= lat <= 40.4 and -98.5 <= lon <= -97.5:
            return (50.0, 50.0, 0.0, 0.0)  # No Travel for 35,000 lb on route-1
        if 40.6 <= lat <= 41.4 and -98.5 <= lon <= -97.5:
            return (5.0, 5.0, 0.0, 2.5)  # Severe snow on route-2
        return CALM(lat, lon, ts)

    install(three_routes, storm)
    res = plan(load=35_000)
    r = by_id(res)
    assert r["route-1"]["blocked"] and not r["route-2"]["blocked"]
    assert res["recommended_route_id"] == "route-3"  # route-3 is clean
    assert r["route-2"]["rank"] < r["route-1"]["rank"]


def test_high_miles_break_ties_after_severe(install, three_routes):
    def storm(lat, lon, ts):
        if 39.6 <= lat <= 40.4 and -98.5 <= lon <= -97.5:
            return (40.0, 40.0, 0.0, 0.0)  # High on route-1
        if 40.6 <= lat <= 41.4 and -98.5 <= lon <= -97.0:
            return (30.0, 30.0, 0.0, 0.0)  # Moderate only on route-2 (more miles, but not High)
        return CALM(lat, lon, ts)

    install(three_routes, storm)
    res = plan(load=20_000)
    r = by_id(res)
    assert r["route-1"]["miles_by_level"]["high"] > 0 and r["route-2"]["miles_by_level"]["high"] == 0
    assert r["route-2"]["rank"] < r["route-1"]["rank"]
    assert res["recommended_route_id"] == "route-3"  # route-3 is fully clean


def test_rain_and_snow_levels_reported_per_checkpoint(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, rain=0.6, snow=1.5, **BOX))  # rain Severe, snow High
    cp = max(by_id(plan())["route-1"]["checkpoints"], key=lambda c: c["level"])
    assert (cp["rain_level"], cp["snow_level"], cp["level"]) == (3, 2, 3)
    assert cp["rain_in_hr"] == pytest.approx(0.6) and cp["snow_in_hr"] == pytest.approx(1.5)
    assert len(cp["reasons"]) == 2


def test_every_route_blocked_warns_and_still_recommends(install, three_routes):
    install(three_routes, storm_band(38.0, 42.0, wind=60, lon_lo=-98.5, lon_hi=-97.5))
    res = plan()
    assert all(r["blocked"] for r in res["routes"])
    assert any("Every route crosses a No Travel" in w for w in res["warnings"])
    assert res["recommended_route_id"] in {"route-1", "route-2", "route-3"}


def test_severe_on_best_route_warns(install, three_routes):
    install(three_routes, storm_band(38.0, 42.0, wind=50, lon_lo=-98.5, lon_hi=-97.5))
    assert any("still has Severe" in w for w in plan()["warnings"])


# --------------------------------------------------------------------------- ETA-based sampling


def test_weather_is_sampled_at_arrival_time_not_departure(install):
    """Same corridor, same storm (active for the first 2 h only). The fast truck drives into it, the slow one arrives after it ends."""
    fast = straight_route(40.0, -100.0, 300, mph=60)
    slow = straight_route(40.0, -100.0, 300, mph=30)
    install([fast, slow], storm_band(39.6, 40.4, wind=50, t_from=DEP_TS - 3600, t_to=DEP_TS + 2 * 3600, **BOX))
    res = plan(load=20_000)
    r = by_id(res)
    assert r["route-1"]["miles_by_level"]["severe"] > 0
    assert r["route-2"]["miles_by_level"]["severe"] == 0
    assert res["recommended_route_id"] == "route-2"  # slower, but the weather is gone when it gets there


def test_departure_time_changes_the_outcome(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=50, t_from=DEP_TS - 3600, t_to=DEP_TS + 3 * 3600, **BOX))
    now = planner.plan_trip(O, D, DEPARTURE, 20_000, 25)
    later = planner.plan_trip(O, D, DEPARTURE + timedelta(hours=8), 20_000, 25)
    assert by_id(now)["route-1"]["max_level"] == 3
    assert by_id(later)["route-1"]["max_level"] == 0


def test_hours_of_service_delays_eta_into_later_weather(install):
    long_route = straight_route(40.0, -110.0, 800, mph=60)  # 13.3 h of driving
    storm = storm_band(39.0, 41.0, wind=50, lon_lo=-130, lon_hi=-60, t_from=DEP_TS + 14 * 3600)
    install([long_route], storm)
    no_breaks = planner.plan_trip(O, D, DEPARTURE, 20_000, 50, hos=False)["routes"][0]
    with_breaks = planner.plan_trip(O, D, DEPARTURE, 20_000, 50, hos=True)["routes"][0]
    assert no_breaks["duration_s"] == no_breaks["driving_s"] == pytest.approx(800 / 60 * 3600, abs=2)
    assert with_breaks["driving_s"] == no_breaks["driving_s"]
    assert with_breaks["duration_s"] == pytest.approx(no_breaks["duration_s"] + 30 * 60 + 10 * 3600, abs=2)
    assert no_breaks["max_level"] == 0  # arrives before the storm starts
    assert with_breaks["max_level"] == 3  # rest stops push the last checkpoints into it
    assert with_breaks["arrival"] > no_breaks["arrival"]


# --------------------------------------------------------------------------- gusts


def test_gust_mode_rates_wind_by_gusts(install, three_routes):
    install(three_routes, storm_band(39.6, 40.4, wind=20, gust=50, **BOX))
    assert by_id(plan(gusts=False))["route-1"]["max_level"] == 0
    assert by_id(plan(gusts=True))["route-1"]["max_level"] == 3
    assert plan(gusts=True)["options"]["use_gusts"] is True


# --------------------------------------------------------------------------- forecast edge


def test_forecast_shorter_than_trip_is_flagged(monkeypatch, three_routes):
    from routing import osrm

    monkeypatch.setattr(osrm, "get_routes", lambda o, d, count=3: three_routes)
    monkeypatch.setattr(planner.osrm, "get_routes", lambda o, d, count=3: three_routes)

    def short(points, start, end):
        out = make_series(CALM, start, start + timedelta(hours=1), points)
        return {k: HourlySeries(v.start_ts, v.wind_mph[:2], v.gust_mph[:2], v.rain_in_hr[:2], v.snow_in_hr[:2]) for k, v in out.items()}

    monkeypatch.setattr(planner, "fetch_series", short)
    res = plan()
    assert all(r["forecast_clamped"] for r in res["routes"])
    assert any("outside the available forecast" in w for w in res["warnings"])


# --------------------------------------------------------------------------- heatmap


def test_heatmap_shape_and_hourly_levels(install, three_routes):
    # storm in the box only between hours 10 and 20 after departure
    install(three_routes, storm_band(36.0, 44.5, wind=50, t_from=DEP_TS + 10 * 3600, t_to=DEP_TS + 20 * 3600, lon_lo=-130, lon_hi=-60))
    res = planner.heatmap(O, D, DEPARTURE, 20_000)
    assert res["hours"] == 48 and res["spacing_mi"] > 0
    pts = res["points"]
    assert 20 < len(pts) <= planner.MAX_HEATMAP_POINTS
    for p in pts:
        assert len(p["level"]) == len(p["wind_mph"]) == len(p["rain_in_hr"]) == len(p["snow_in_hr"]) == 49
    assert all(p["level"][0] == 0 for p in pts)  # calm at departure hour
    assert all(p["level"][15] == 3 for p in pts)  # storm mid-window (Severe for 20,000 lb)
    assert all(p["level"][30] == 0 for p in pts)  # over again
    assert res["start"] == DEPARTURE.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_heatmap_respects_load_weight(install, three_routes):
    install(three_routes, storm_band(36.0, 44.5, wind=50, lon_lo=-130, lon_hi=-60))
    light = planner.heatmap(O, D, DEPARTURE, 20_000)["points"]
    heavy = planner.heatmap(O, D, DEPARTURE, 35_000)["points"]
    assert {p["level"][5] for p in light} == {3} and {p["level"][5] for p in heavy} == {4}


def test_heatmap_points_cover_the_corridor_laterally(install, three_routes):
    install(three_routes)
    pts, spacing = planner.heatmap_sample_points(three_routes)
    lats = [p[0] for p in pts]
    assert min(lats) < 39.0 - 0.05 and max(lats) > 41.0 + 0.05  # extends beyond the outermost routes
    assert len(set(round(p[0] / 0.05) * 1000 + round(p[1] / 0.05) for p in pts)) == len(pts)  # deduplicated


def test_heatmap_point_cap_holds_even_for_very_long_corridors(install):
    long_routes = [straight_route(40.0 + i, -120.0, 2400) for i in range(3)]
    pts, spacing = planner.heatmap_sample_points(long_routes)
    assert len(pts) <= planner.MAX_HEATMAP_POINTS and spacing >= 12
