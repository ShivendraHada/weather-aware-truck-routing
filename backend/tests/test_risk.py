import pytest

from routing.risk import Risk, assess, classify_rain, classify_snow, classify_wind


@pytest.mark.parametrize("mph,expected", [
    (0, Risk.LOW), (24.9, Risk.LOW), (25, Risk.MODERATE), (34.9, Risk.MODERATE),
    (35, Risk.HIGH), (44.9, Risk.HIGH), (45, Risk.SEVERE), (54.9, Risk.SEVERE),
    (55, Risk.NO_TRAVEL), (80, Risk.NO_TRAVEL),
])
def test_wind_bands(mph, expected):
    assert classify_wind(mph) == expected


@pytest.mark.parametrize("rate,expected", [
    (0, Risk.LOW), (0.099, Risk.LOW), (0.10, Risk.MODERATE), (0.25, Risk.MODERATE),
    (0.251, Risk.HIGH), (0.50, Risk.HIGH), (0.501, Risk.SEVERE), (1.00, Risk.SEVERE),
    (1.001, Risk.NO_TRAVEL),
])
def test_rain_bands(rate, expected):
    assert classify_rain(rate) == expected


@pytest.mark.parametrize("rate,expected", [
    (0.49, Risk.LOW), (0.5, Risk.MODERATE), (1.0, Risk.MODERATE), (1.01, Risk.HIGH),
    (2.0, Risk.HIGH), (2.01, Risk.SEVERE), (3.0, Risk.SEVERE), (3.01, Risk.NO_TRAVEL),
])
def test_snow_bands(rate, expected):
    assert classify_snow(rate) == expected


def test_wind_55_is_no_travel_for_any_load():
    assert assess(55, 0, 0, 0).level == Risk.NO_TRAVEL


def test_heavy_load_in_45_to_54_wind_is_no_travel():
    assert assess(50, 0, 0, 30_001).level == Risk.NO_TRAVEL
    assert assess(50, 0, 0, 30_000).level == Risk.SEVERE  # rule is strictly >30,000


def test_heavy_load_in_35_to_44_wind_is_severe():
    assert assess(40, 0, 0, 40_001).level == Risk.SEVERE
    assert assess(40, 0, 0, 40_000).level == Risk.HIGH  # strictly >40,000
    assert assess(34, 0, 0, 80_000).level == Risk.MODERATE  # rule starts at 35


def test_load_rule_never_lowers_level():
    assert assess(40, 1.5, 0, 45_000).level == Risk.NO_TRAVEL  # rain dominates


def test_overall_is_worst_condition_and_reasons_listed():
    a = assess(10, 0.3, 2.5, 10_000)
    assert a.level == Risk.SEVERE
    assert len(a.reasons) == 2
