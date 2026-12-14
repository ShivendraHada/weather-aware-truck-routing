import pytest

from routing.hos import elapsed_with_breaks

H = 3600


def test_short_trip_has_no_breaks():
    assert elapsed_with_breaks(5 * H) == 5 * H
    assert elapsed_with_breaks(0) == 0


def test_no_break_added_at_exact_8h_end_of_trip():
    assert elapsed_with_breaks(8 * H) == 8 * H


def test_30_minute_break_after_8_hours():
    assert elapsed_with_breaks(9 * H) == 9 * H + 30 * 60


def test_10_hour_rest_after_11_hours_driving():
    # 8h + 0.5h break + 3h = 11h driving -> 10h rest -> 1h more driving
    assert elapsed_with_breaks(12 * H) == 12 * H + 30 * 60 + 10 * H


def test_long_trip_example():
    # 13.33h driving: 8h, 0.5h break, 3h, 10h rest, 2.33h
    assert elapsed_with_breaks(13 * H + 20 * 60) == pytest.approx(13 * H + 20 * 60 + 30 * 60 + 10 * H)


def test_monotonic_and_never_less_than_driving_time():
    prev = 0.0
    for minutes in range(0, 60 * 40, 17):
        e = elapsed_with_breaks(minutes * 60)
        assert e >= minutes * 60 and e >= prev
        prev = e


def test_negative_driving_is_zero():
    assert elapsed_with_breaks(-5) == 0
