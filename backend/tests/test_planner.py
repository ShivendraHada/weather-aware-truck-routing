from routing.geo import Polyline, decode_polyline, simplify
from routing.planner import checkpoint_distances, effective_interval, explain_choice, ranking_key, segment_bounds


def test_checkpoint_distances_include_endpoints():
    d = checkpoint_distances(120, 50)
    assert d == [0.0, 50, 100, 120]
    assert checkpoint_distances(100, 50)[-1] == 100  # no near-duplicate end


def test_segments_tile_the_route_exactly():
    d = checkpoint_distances(137.0, 25)
    b = segment_bounds(d)
    assert b[0][0] == 0 and b[-1][1] == 137.0
    assert all(b[i][1] == b[i + 1][0] for i in range(len(b) - 1))
    assert abs(sum(e - s for s, e in b) - 137.0) < 1e-9


def test_effective_interval_raised_for_very_long_routes():
    assert effective_interval(10, 500) == 10
    assert effective_interval(10, 2500) == 10
    assert effective_interval(10, 4000) == 25


def mk(label, nt=0, sev=0, high=0, avg=0.0, hours=10):
    return {"label": label, "avg_risk": avg, "duration_s": hours * 3600,
            "miles_by_level": {"no_travel": nt, "severe": sev, "high": high}}


def test_ranking_order_follows_brief():
    fewer_severe_but_slow = mk("A", sev=0, high=100, hours=20)
    more_severe_but_fast = mk("B", sev=10, high=0, hours=5)
    assert ranking_key(fewer_severe_but_slow) < ranking_key(more_severe_but_fast)
    assert ranking_key(mk("C", high=5)) < ranking_key(mk("D", high=50))
    assert ranking_key(mk("E", avg=0.5, hours=30)) < ranking_key(mk("F", avg=0.9, hours=1))
    assert ranking_key(mk("G", hours=5)) < ranking_key(mk("H", hours=6))


def test_no_travel_miles_beat_everything():
    assert ranking_key(mk("A", sev=200)) < ranking_key(mk("B", nt=5))


def test_explanation_names_first_deciding_criterion():
    msg = explain_choice(mk("A", sev=0, hours=9), mk("B", sev=40, hours=5))
    assert "Severe miles" in msg and "A" in msg


def test_polyline_decode_and_slice():
    pts = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", 5)
    assert pts[0] == (38.5, -120.2)
    line = Polyline([(0, 0), (0, 1), (0, 2)], total_m=200_000)
    assert line.point_at(100_000) == (0, 1)
    sl = line.slice(50_000, 150_000)
    assert sl[0] == (0, 0.5) and sl[-1] == (0, 1.5) and (0, 1) in sl


def test_simplify_drops_collinear_points():
    pts = [(0, i * 0.001) for i in range(50)]
    assert len(simplify(pts, 10)) == 2


def test_explanation_mentions_why_fastest_was_passed_over():
    fast = mk("A", sev=40, hours=5)
    best = mk("B", sev=0, hours=6)
    other = mk("C", sev=0, hours=7)
    msg = explain_choice(best, other, fastest=fast)
    assert "travel time" in msg and "fastest route (A)" in msg and "Severe miles" in msg


def test_explanation_when_best_is_fastest_has_no_extra_sentence():
    best = mk("A", hours=5)
    assert "passed over" not in explain_choice(best, mk("B", hours=6), fastest=best)
