"""Weather risk classification.

Pure functions only (no I/O) so the rules can be unit-tested exhaustively.

Threshold table from the brief::

    Condition   Low        Moderate     High        Severe      No Travel
    Wind        <25 mph    25-34        35-44       45-54       >=55 mph
    Rain        <0.10      0.10-0.25    0.25-0.50   0.50-1.00   >1.00   (in/hr)
    Snow        <0.5       0.5-1.0      1.0-2.0     2.0-3.0     >3.0    (in/hr)

Boundary decisions (the table is ambiguous where bands touch):

* Wind is quoted in whole mph with an explicit ``>=55`` top band, so bands are
  half-open ``[lo, hi)``: 34.9 mph is Moderate, 35.0 mph is High.
* Rain/snow top band is "> 1.00" / "> 3.00", which makes 1.00 / 3.00 itself
  Severe. Bands are therefore ``(lo, hi]`` for the upper edges, except that
  Low is "< x" so the first Moderate value is exactly x. Example for rain:
  0.0999 Low, 0.10 Moderate, 0.25 Moderate, 0.2501 High, 1.00 Severe, 1.0001 No Travel.

Load rules (applied to the wind condition only, as written in the brief):

* wind >= 55 mph            -> No Travel for any load
* 45 <= wind < 55 and load > 30,000 lb -> No Travel
* 35 <= wind < 45 and load > 40,000 lb -> Severe (never lowers a worse level)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class Risk(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return {
            Risk.LOW: "Low",
            Risk.MODERATE: "Moderate",
            Risk.HIGH: "High",
            Risk.SEVERE: "Severe",
            Risk.NO_TRAVEL: "No Travel",
        }[self]


# Wind bands: lower bound (inclusive) of each level above LOW, in mph.
WIND_LOWER_BOUNDS = (25.0, 35.0, 45.0, 55.0)  # MODERATE, HIGH, SEVERE, NO_TRAVEL

# Rain / snow bands: upper bound (inclusive) of each level below NO_TRAVEL, in in/hr.
# LOW is "< first bound" (strict), the remaining bounds are inclusive.
RAIN_BOUNDS = (0.10, 0.25, 0.50, 1.00)
SNOW_BOUNDS = (0.5, 1.0, 2.0, 3.0)

LOAD_NO_TRAVEL_WIND_MIN = 45.0
LOAD_NO_TRAVEL_WEIGHT_LB = 30_000
LOAD_SEVERE_WIND_MIN = 35.0
LOAD_SEVERE_WEIGHT_LB = 40_000


def classify_wind(mph: float) -> Risk:
    level = Risk.LOW
    for bound in WIND_LOWER_BOUNDS:
        if mph >= bound:
            level = Risk(level + 1)
    return level


def _classify_precip(rate: float, bounds: tuple[float, float, float, float]) -> Risk:
    low_max, mod_max, high_max, severe_max = bounds
    if rate < low_max:
        return Risk.LOW
    if rate <= mod_max:
        return Risk.MODERATE
    if rate <= high_max:
        return Risk.HIGH
    if rate <= severe_max:
        return Risk.SEVERE
    return Risk.NO_TRAVEL


def classify_rain(in_per_hr: float) -> Risk:
    return _classify_precip(in_per_hr, RAIN_BOUNDS)


def classify_snow(in_per_hr: float) -> Risk:
    return _classify_precip(in_per_hr, SNOW_BOUNDS)


def apply_load_rules(wind_mph: float, load_lb: float, wind_level: Risk) -> tuple[Risk, str | None]:
    """Escalate the wind level according to the load rules.

    Returns the (possibly raised) level and a human-readable reason when a load
    rule changed the outcome.
    """
    if wind_mph >= WIND_LOWER_BOUNDS[3]:
        return Risk.NO_TRAVEL, None  # already No Travel for any load
    if wind_mph >= LOAD_NO_TRAVEL_WIND_MIN and load_lb > LOAD_NO_TRAVEL_WEIGHT_LB:
        return Risk.NO_TRAVEL, (
            f"Wind {wind_mph:.0f} mph with a {load_lb:,.0f} lb load (>{LOAD_NO_TRAVEL_WEIGHT_LB:,} lb) is No Travel"
        )
    if wind_mph >= LOAD_SEVERE_WIND_MIN and load_lb > LOAD_SEVERE_WEIGHT_LB:
        if wind_level < Risk.SEVERE:
            return Risk.SEVERE, (
                f"Wind {wind_mph:.0f} mph with a {load_lb:,.0f} lb load (>{LOAD_SEVERE_WEIGHT_LB:,} lb) is Severe"
            )
    return wind_level, None


@dataclass(frozen=True)
class WeatherAssessment:
    wind_mph: float
    rain_in_hr: float
    snow_in_hr: float
    wind_level: Risk
    rain_level: Risk
    snow_level: Risk
    level: Risk
    reasons: tuple[str, ...] = field(default_factory=tuple)


def assess(wind_mph: float, rain_in_hr: float, snow_in_hr: float, load_lb: float) -> WeatherAssessment:
    """Classify one weather sample for a given load. Overall level = worst condition."""
    reasons: list[str] = []

    wind_level = classify_wind(wind_mph)
    wind_level, load_reason = apply_load_rules(wind_mph, load_lb, wind_level)
    rain_level = classify_rain(rain_in_hr)
    snow_level = classify_snow(snow_in_hr)

    if wind_level >= Risk.MODERATE:
        reasons.append(load_reason or f"Wind {wind_mph:.0f} mph is {wind_level.label}")
    if rain_level >= Risk.MODERATE:
        reasons.append(f"Rain {rain_in_hr:.2f} in/hr is {rain_level.label}")
    if snow_level >= Risk.MODERATE:
        reasons.append(f"Snow {snow_in_hr:.2f} in/hr is {snow_level.label}")

    return WeatherAssessment(
        wind_mph=wind_mph,
        rain_in_hr=rain_in_hr,
        snow_in_hr=snow_in_hr,
        wind_level=wind_level,
        rain_level=rain_level,
        snow_level=snow_level,
        level=max(wind_level, rain_level, snow_level),
        reasons=tuple(reasons),
    )
