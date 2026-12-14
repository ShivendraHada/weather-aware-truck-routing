"""Trip planning: routes -> ETA-timed weather checkpoints -> risk -> recommendation."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import osrm
from .hos import elapsed_with_breaks
from .geo import METERS_PER_MILE, LatLon, bearing_deg, interp_piecewise, offset_point
from .osrm import RouteGeometry
from .risk import Risk, WeatherAssessment, assess
from .weather import HourlySeries, fetch_series, point_key

ALLOWED_INTERVALS = (10, 25, 50)
MAX_CHECKPOINTS_PER_ROUTE = 260  # lets 10-mile spacing work up to ~2,600-mile trips
HEATMAP_HOURS = 48  # slider covers 0..48 inclusive
MAX_HEATMAP_POINTS = 180  # keeps plan + heatmap well under the free provider quota
ROUTE_COLORS = ("#2563eb", "#9333ea", "#0d9488")


# --------------------------------------------------------------------------- checkpoints


def effective_interval(requested: int, longest_route_mi: float) -> int:
    """Smallest allowed interval >= requested that keeps checkpoint count manageable."""
    for interval in ALLOWED_INTERVALS:
        if interval >= requested and longest_route_mi / interval + 1 <= MAX_CHECKPOINTS_PER_ROUTE:
            return interval
    return ALLOWED_INTERVALS[-1]


def checkpoint_distances(total_mi: float, interval_mi: float) -> list[float]:
    """Origin, every ``interval_mi``, and the destination (never a near-duplicate)."""
    dists = [0.0]
    d = interval_mi
    while d < total_mi - 1.0:
        dists.append(d)
        d += interval_mi
    dists.append(total_mi)
    return dists


def segment_bounds(dists: list[float]) -> list[tuple[float, float]]:
    """Stretch of road each checkpoint is responsible for: midpoint-to-midpoint."""
    mids = [(a + b) / 2 for a, b in zip(dists, dists[1:])]
    starts = [0.0] + mids
    ends = mids + [dists[-1]]
    return list(zip(starts, ends))


def time_at_distance_s(route: RouteGeometry, dist_m: float) -> float:
    """Driving time (no breaks) needed to reach ``dist_m`` along the route."""
    knots = route.knot_dist_m
    scaled = dist_m * (knots[-1] / route.path.total_m) if route.path.total_m else dist_m
    return interp_piecewise(knots, route.knot_time_s, scaled)


def trip_elapsed_s(driving_s: float, hos: bool) -> float:
    """Wall-clock time for ``driving_s`` of driving, optionally including required rest breaks."""
    return elapsed_with_breaks(driving_s) if hos else driving_s


@dataclass
class Checkpoint:
    index: int
    distance_mi: float
    seg_start_mi: float
    seg_end_mi: float
    lat: float
    lon: float
    eta: datetime
    assessment: WeatherAssessment
    forecast_clamped: bool

    @property
    def seg_miles(self) -> float:
        return self.seg_end_mi - self.seg_start_mi


def build_checkpoints(
    route: RouteGeometry,
    interval_mi: float,
    departure: datetime,
    load_lb: float,
    series: dict,
    hos: bool = False,
    use_gusts: bool = False,
) -> list[Checkpoint]:
    dists = checkpoint_distances(route.distance_mi, interval_mi)
    bounds = segment_bounds(dists)
    checkpoints: list[Checkpoint] = []
    for i, (d_mi, (s_mi, e_mi)) in enumerate(zip(dists, bounds)):
        lat, lon = route.path.point_at(d_mi * METERS_PER_MILE)
        driving_s = time_at_distance_s(route, d_mi * METERS_PER_MILE)
        eta = departure + timedelta(seconds=trip_elapsed_s(driving_s, hos))
        hourly: HourlySeries = series[point_key(lat, lon)]
        sample = hourly.at(eta.timestamp())
        assessment = assess(sample.wind(use_gusts), sample.rain_in_hr, sample.snow_in_hr, load_lb)
        checkpoints.append(Checkpoint(i, d_mi, s_mi, e_mi, lat, lon, eta, assessment, sample.clamped))
    return checkpoints


# --------------------------------------------------------------------------- summaries


def miles_by_level(checkpoints: list[Checkpoint]) -> dict[Risk, float]:
    totals = {level: 0.0 for level in Risk}
    for cp in checkpoints:
        totals[cp.assessment.level] += cp.seg_miles
    return totals


def average_risk(checkpoints: list[Checkpoint]) -> float:
    """Mile-weighted mean risk level on the 0 (Low) .. 4 (No Travel) scale."""
    total = sum(cp.seg_miles for cp in checkpoints)
    if total <= 0:
        return float(checkpoints[0].assessment.level)
    return sum(cp.assessment.level * cp.seg_miles for cp in checkpoints) / total


def ranking_key(summary: dict) -> tuple:
    """Lower is better. Order follows the brief; No Travel miles come first because
    a route that crosses a No Travel zone cannot be driven at all."""
    m = summary["miles_by_level"]
    return (
        round(m["no_travel"], 1),
        round(m["severe"], 1),
        round(m["high"], 1),
        round(summary["avg_risk"], 3),
        round(summary["duration_s"] / 60.0),
    )


CRITERIA = (
    ("no_travel", "No Travel miles", lambda s: s["miles_by_level"]["no_travel"], "{:.0f} mi"),
    ("severe", "Severe miles", lambda s: s["miles_by_level"]["severe"], "{:.0f} mi"),
    ("high", "High miles", lambda s: s["miles_by_level"]["high"], "{:.0f} mi"),
    ("avg_risk", "average risk", lambda s: s["avg_risk"], "{:.2f}"),
    ("duration", "travel time", lambda s: s["duration_s"] / 3600.0, "{:.1f} h"),
)


def _deciding_criterion(best: dict, other: dict):
    """First criterion (in brief order) where ``best`` beats ``other``: (label, best value, other value)."""
    for (_, label, getter, fmt), a, b in zip(CRITERIA, ranking_key(best), ranking_key(other)):
        if a != b:
            return label, fmt.format(getter(best)), fmt.format(getter(other))
    return None


def explain_choice(best: dict, runner_up: dict | None, fastest: dict | None = None) -> str:
    if runner_up is None:
        return "Only one route was available."
    deciding = _deciding_criterion(best, runner_up)
    if deciding is None:
        text = f"{best['label']} ties on every risk measure and is the fastest."
    else:
        label, mine, theirs = deciding
        text = f"{best['label']} has the lowest {label} ({mine} vs {theirs} on {runner_up['label']})."
    # Make it obvious why the fastest route was not picked.
    if fastest is not None and fastest is not best and fastest is not runner_up:
        passed = _deciding_criterion(best, fastest)
        if passed:
            label, mine, theirs = passed
            text += f" The fastest route ({fastest['label']}) was passed over for {label} ({theirs} vs {mine})."
    elif fastest is runner_up and fastest is not best:
        pass  # already named in the sentence above
    return text


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r5(p: LatLon) -> list[float]:
    return [round(p[0], 5), round(p[1], 5)]


def route_payload(
    index: int, route: RouteGeometry, checkpoints: list[Checkpoint], departure: datetime, hos: bool = False
) -> dict:
    miles = miles_by_level(checkpoints)
    elapsed_s = trip_elapsed_s(route.duration_s, hos)
    arrival = departure + timedelta(seconds=elapsed_s)

    # Contiguous same-level stretches for map colouring.
    segments: list[dict] = []
    for cp in checkpoints:
        level = int(cp.assessment.level)
        if segments and segments[-1]["level"] == level:
            segments[-1]["end_mi"] = cp.seg_end_mi
        else:
            segments.append({"level": level, "start_mi": cp.seg_start_mi, "end_mi": cp.seg_end_mi})
    for seg in segments:
        pts = route.path.slice(seg["start_mi"] * METERS_PER_MILE, seg["end_mi"] * METERS_PER_MILE)
        seg["path"] = [_r5(p) for p in pts]
        seg["start_mi"], seg["end_mi"] = round(seg["start_mi"], 2), round(seg["end_mi"], 2)

    worst = max(checkpoints, key=lambda c: (c.assessment.level, -c.index))
    return {
        "id": f"route-{index + 1}",
        "label": f"Route {chr(65 + index)}",
        "via": route.via,
        "color": ROUTE_COLORS[index % len(ROUTE_COLORS)],
        "distance_mi": round(route.distance_mi, 1),
        "duration_s": round(elapsed_s),  # travel time incl. required breaks when HOS is on
        "driving_s": round(route.duration_s),
        "departure": iso(departure),
        "arrival": iso(arrival),
        "path": [_r5(p) for p in route.path.points],
        "segments": segments,
        "miles_by_level": {level.name.lower(): round(miles[level], 1) for level in Risk},
        "avg_risk": round(average_risk(checkpoints), 3),
        "max_level": int(worst.assessment.level),
        "worst_checkpoint": worst.index,
        "blocked": miles[Risk.NO_TRAVEL] > 0,
        "forecast_clamped": any(c.forecast_clamped for c in checkpoints),
        "checkpoints": [
            {
                "index": cp.index,
                "distance_mi": round(cp.distance_mi, 1),
                "lat": round(cp.lat, 5),
                "lon": round(cp.lon, 5),
                "eta": iso(cp.eta),
                "wind_mph": round(cp.assessment.wind_mph, 1),
                "rain_in_hr": round(cp.assessment.rain_in_hr, 3),
                "snow_in_hr": round(cp.assessment.snow_in_hr, 3),
                "wind_level": int(cp.assessment.wind_level),
                "rain_level": int(cp.assessment.rain_level),
                "snow_level": int(cp.assessment.snow_level),
                "level": int(cp.assessment.level),
                "reasons": list(cp.assessment.reasons),
                "segment_miles": round(cp.seg_miles, 1),
            }
            for cp in checkpoints
        ],
    }


# --------------------------------------------------------------------------- orchestration


def weather_window(departure: datetime, longest_duration_s: float) -> tuple[datetime, datetime]:
    """One window used by both the plan and the heatmap so forecasts are shared."""
    start = departure.replace(minute=0, second=0, microsecond=0)
    hours = max(HEATMAP_HOURS, math.ceil(longest_duration_s / 3600)) + 2
    return start, start + timedelta(hours=hours)


def plan_trip(
    origin: LatLon,
    dest: LatLon,
    departure: datetime,
    load_lb: float,
    interval_mi: int,
    hos: bool = False,
    use_gusts: bool = False,
) -> dict:
    routes = osrm.get_routes(origin, dest, count=3)
    warnings: list[str] = []

    interval = effective_interval(interval_mi, max(r.distance_mi for r in routes))
    if interval != interval_mi:
        warnings.append(
            f"Checkpoint spacing raised from {interval_mi} to {interval} miles to keep this long trip responsive."
        )
    if len(routes) < 3:
        warnings.append(f"Only {len(routes)} distinct route(s) could be found for this trip.")

    start, end = weather_window(departure, max(trip_elapsed_s(r.duration_s, hos) for r in routes))
    wanted: list[LatLon] = []
    for route in routes:
        for d in checkpoint_distances(route.distance_mi, interval):
            wanted.append(route.path.point_at(d * METERS_PER_MILE))
    series = fetch_series(wanted, start, end)

    payloads = []
    for i, route in enumerate(routes):
        cps = build_checkpoints(route, interval, departure, load_lb, series, hos, use_gusts)
        payloads.append(route_payload(i, route, cps, departure, hos))

    fastest = min(payloads, key=lambda p: p["duration_s"])
    shortest = min(payloads, key=lambda p: p["distance_mi"])
    for p in payloads:
        p["is_fastest"] = p is fastest
        p["is_shortest"] = p is shortest

    ranked = sorted(payloads, key=ranking_key)
    for rank, p in enumerate(ranked, start=1):
        p["rank"] = rank
    best = ranked[0]
    best["recommended"] = True
    for p in payloads:
        p.setdefault("recommended", False)

    if all(p["blocked"] for p in payloads):
        warnings.append(
            "Every route crosses a No Travel zone at the estimated arrival time. "
            "Consider a different departure time."
        )
    elif best["max_level"] >= Risk.SEVERE:
        warnings.append("The recommended route still has Severe weather — review the checkpoints before leaving.")
    if any(p["forecast_clamped"] for p in payloads):
        warnings.append("Some arrival times fall outside the available forecast; the nearest forecast hour was used.")

    return {
        "routes": payloads,
        "recommended_route_id": best["id"],
        "recommendation": {
            "route_id": best["id"],
            "reason": explain_choice(best, ranked[1] if len(ranked) > 1 else None, fastest),
            "criteria": [name for name, *_ in CRITERIA],
            "ranking": [p["id"] for p in ranked],
        },
        "checkpoint_interval_mi": interval,
        "options": {"hos": hos, "use_gusts": use_gusts},
        "warnings": warnings,
        "weather_source": f"{getattr(series, 'provider', 'Open-Meteo')} hourly forecast",
        "generated_at": iso(datetime.now(timezone.utc)),
    }


# --------------------------------------------------------------------------- heatmap


def heatmap_sample_points(routes: list[RouteGeometry]) -> tuple[list[LatLon], float]:
    """Points spread along and across the corridor of all candidate routes (at most MAX_HEATMAP_POINTS)."""
    total_mi = sum(r.distance_mi for r in routes)
    spacing = min(max(total_mi * 3 / MAX_HEATMAP_POINTS, 12.0), 80.0)
    while True:
        points = _corridor_points(routes, spacing)
        if len(points) <= MAX_HEATMAP_POINTS or spacing >= 400:
            return points, spacing
        spacing *= 1.1  # rounding/endpoints pushed us over the cap: thin out and retry


def _corridor_points(routes: list[RouteGeometry], spacing: float) -> list[LatLon]:
    lateral = min(max(spacing * 0.6, 8.0), 25.0)
    cells: dict[tuple[int, int], LatLon] = {}
    for route in routes:
        n = max(1, round(route.distance_mi / spacing))
        for i in range(n + 1):
            d_m = route.distance_m * i / n
            center = route.path.point_at(d_m)
            heading = bearing_deg(route.path.point_at(max(0.0, d_m - 3000)), route.path.point_at(min(route.distance_m, d_m + 3000)))
            for offset_mi, side in ((0.0, 0), (lateral, 90), (lateral, -90)):
                p = center if side == 0 else offset_point(center, heading + side, offset_mi * METERS_PER_MILE)
                cells.setdefault((round(p[0] / 0.05), round(p[1] / 0.05)), p)
    return list(cells.values())


def heatmap(origin: LatLon, dest: LatLon, departure: datetime, load_lb: float, hos: bool = False, use_gusts: bool = False) -> dict:
    routes = osrm.get_routes(origin, dest, count=3)
    points, spacing = heatmap_sample_points(routes)
    start, end = weather_window(departure, max(trip_elapsed_s(r.duration_s, hos) for r in routes))
    series = fetch_series(points, start, end)

    t0 = departure.replace(minute=0, second=0, microsecond=0)
    out = []
    for lat, lon in points:
        hourly = series[point_key(lat, lon)]
        wind, rain, snow, level = [], [], [], []
        for h in range(HEATMAP_HOURS + 1):
            smp = hourly.at((t0 + timedelta(hours=h)).timestamp())
            w = smp.wind(use_gusts)
            a = assess(w, smp.rain_in_hr, smp.snow_in_hr, load_lb)
            wind.append(round(w, 1))
            rain.append(round(smp.rain_in_hr, 3))
            snow.append(round(smp.snow_in_hr, 3))
            level.append(int(a.level))
        out.append({"lat": round(lat, 4), "lon": round(lon, 4), "wind_mph": wind, "rain_in_hr": rain, "snow_in_hr": snow, "level": level})
    return {
        "start": iso(t0),
        "hours": HEATMAP_HOURS,
        "spacing_mi": round(spacing, 1),
        "points": out,
    }
