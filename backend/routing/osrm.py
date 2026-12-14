"""Route generation on top of the public OSRM HTTP API.

OSRM's ``alternatives`` option often returns only one or two routes, so when
fewer than ``count`` distinct routes come back we ask for extra routes through
"via" waypoints pushed sideways from the middle of the fastest route, keeping
only candidates that are genuinely different and not absurdly long.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests
from django.conf import settings
from django.core.cache import cache

from .geo import (
    METERS_PER_MILE,
    LatLon,
    Polyline,
    bearing_deg,
    decode_polyline,
    haversine_m,
    simplify,
)

logger = logging.getLogger(__name__)

# OSRM's public profile is a *car* profile. Heavy trucks are speed-governed, so
# every step is slowed to at most this speed (62 mph ~ 100 km/h).
TRUCK_MAX_SPEED_MS = 100_000 / 3600
# Geometry sent to the browser / used for slicing: ~30 m tolerance keeps curves.
SIMPLIFY_TOLERANCE_M = 30.0
# A candidate must leave the existing routes: at most this share of its length
# may lie within DISTINCT_CORRIDOR_M of another route.
MAX_SHARED_FRACTION = 0.80
DISTINCT_CORRIDOR_M = 3_000.0
# ...and may not take more than this multiple of the fastest route's time (and see below for length).
MAX_DURATION_RATIO = 1.4
# Detours must also stay reasonably close in length to the fastest route.
MAX_DISTANCE_RATIO = 1.35
ROUTE_CACHE_SECONDS = 30 * 60


class RoutingError(Exception):
    """Raised when no route can be produced (bad input, no road connection, upstream down)."""


class NoRouteError(RoutingError):
    """The request was fine but the places cannot be routed (client-side problem, HTTP 422)."""


@dataclass
class RouteGeometry:
    """One route as returned by the routing engine, normalised for the planner."""

    path: Polyline
    distance_m: float
    # Knots for time-at-distance interpolation: cumulative metres / seconds.
    knot_dist_m: list[float]
    knot_time_s: list[float]
    duration_s: float
    via: str  # human-readable road summary, e.g. "I-55 S, I-44 W"
    road_names: list[tuple[str, float]] = field(default_factory=list)

    @property
    def distance_mi(self) -> float:
        return self.distance_m / METERS_PER_MILE


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = settings.UPSTREAM_USER_AGENT
    return s


def _summarise_roads(steps: list[dict]) -> tuple[str, list[tuple[str, float]]]:
    """Name a route after the roads it covers the most distance on."""
    totals: dict[str, float] = {}
    for step in steps:
        label = (step.get("ref") or step.get("name") or "").split(";")[0].strip()
        if label:
            totals[label] = totals.get(label, 0.0) + step.get("distance", 0.0)
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    top = [name for name, _ in ranked[:3]]
    return (", ".join(top) if top else "local roads"), ranked


def _parse_route(raw: dict) -> RouteGeometry:
    points = simplify(decode_polyline(raw["geometry"], 6), SIMPLIFY_TOLERANCE_M)
    path = Polyline(points, total_m=raw["distance"])

    steps = [s for leg in raw["legs"] for s in leg["steps"]]
    knot_d, knot_t = [0.0], [0.0]
    for step in steps:
        dist = step["distance"]
        # Never faster than the truck speed cap.
        dur = max(step["duration"], dist / TRUCK_MAX_SPEED_MS)
        knot_d.append(knot_d[-1] + dist)
        knot_t.append(knot_t[-1] + dur)
    via, ranked = _summarise_roads(steps)
    return RouteGeometry(
        path=path,
        distance_m=knot_d[-1] or raw["distance"],
        knot_dist_m=knot_d,
        knot_time_s=knot_t,
        duration_s=knot_t[-1],
        via=via,
        road_names=ranked,
    )


def _osrm_get(session: requests.Session, coords: list[LatLon], alternatives: bool) -> list[dict]:
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in coords)
    url = f"{settings.OSRM_BASE_URL}/route/v1/driving/{path}"
    params = {
        "alternatives": "3" if alternatives else "false",
        "overview": "full",
        "steps": "true",
        "geometries": "polyline6",
    }
    try:
        resp = session.get(url, params=params, timeout=settings.UPSTREAM_TIMEOUT_S)
    except requests.RequestException as exc:
        raise RoutingError(f"Routing service unreachable: {exc}") from exc
    if resp.status_code >= 500 or resp.status_code == 429:
        raise RoutingError(f"Routing service error (HTTP {resp.status_code}). Try again shortly.")
    data = resp.json()
    code = data.get("code")
    if code == "NoRoute":
        raise NoRouteError("No drivable route exists between those locations.")
    if code == "NoSegment":
        raise NoRouteError("One of the locations is too far from any road.")
    if code != "Ok":
        raise RoutingError(data.get("message") or f"Routing service returned '{code}'.")
    return data["routes"]


def _shared_fraction(candidate: RouteGeometry, other: RouteGeometry) -> float:
    """Share of ``candidate``'s length that runs within the corridor of ``other``."""
    step_m = max(2_000.0, candidate.distance_m / 80)
    other_pts = other.path.points[:: max(1, len(other.path.points) // 600)]
    # Densify "other" lightly by also testing its interpolated points.
    n = int(other.distance_m // 1_500) + 1
    other_pts = other_pts + [other.path.point_at(i * other.distance_m / n) for i in range(n + 1)]
    samples = int(candidate.distance_m // step_m) + 1
    near = 0
    for i in range(samples + 1):
        p = candidate.path.point_at(i * candidate.distance_m / samples)
        if min(haversine_m(p, q) for q in other_pts) <= DISTINCT_CORRIDOR_M:
            near += 1
    return near / (samples + 1)


def _is_distinct(candidate: RouteGeometry, accepted: list[RouteGeometry]) -> bool:
    fastest = min(r.duration_s for r in accepted)
    shortest = min(r.distance_m for r in accepted)
    if candidate.duration_s > fastest * MAX_DURATION_RATIO or candidate.distance_m > shortest * MAX_DISTANCE_RATIO:
        return False
    return all(_shared_fraction(candidate, r) <= MAX_SHARED_FRACTION for r in accepted)


def _via_candidates(base: RouteGeometry, origin: LatLon, dest: LatLon) -> list[list[LatLon]]:
    """Waypoint lists that bend the base route left/right around its middle."""
    from .geo import offset_point

    straight_m = haversine_m(origin, dest)
    # Push out by ~15-25% of the trip length, bounded to a sensible detour size.
    base_offsets = [min(max(straight_m * f, 12_000.0), 160_000.0) for f in (0.15, 0.25)]
    out: list[list[LatLon]] = []
    for frac in (0.5, 0.35, 0.65):
        mid = base.path.point_at(base.distance_m * frac)
        ahead = base.path.point_at(base.distance_m * min(frac + 0.02, 1.0))
        behind = base.path.point_at(base.distance_m * max(frac - 0.02, 0.0))
        heading = bearing_deg(behind, ahead)
        for off in base_offsets:
            for side in (90, -90):
                out.append([origin, offset_point(mid, heading + side, off), dest])
    return out


def _generate(origin: LatLon, dest: LatLon, count: int) -> list[RouteGeometry]:
    session = _session()
    raw_routes = _osrm_get(session, [origin, dest], alternatives=True)
    routes: list[RouteGeometry] = []
    for raw in raw_routes:
        parsed = _parse_route(raw)
        if not routes or _is_distinct(parsed, routes):
            routes.append(parsed)
    routes.sort(key=lambda r: r.duration_s)

    if len(routes) < count:
        candidates = _via_candidates(routes[0], origin, dest)

        def fetch(waypoints: list[LatLon]) -> RouteGeometry | None:
            try:
                got = _osrm_get(_session(), waypoints, alternatives=False)
            except RoutingError as exc:
                logger.info("via candidate failed: %s", exc)
                return None
            return _parse_route(got[0]) if got else None

        # Query candidates in small parallel batches and stop once we have enough.
        with ThreadPoolExecutor(max_workers=3) as pool:
            for start in range(0, len(candidates), 3):
                for cand in pool.map(fetch, candidates[start : start + 3]):
                    if cand and len(routes) < count and _is_distinct(cand, routes):
                        routes.append(cand)
                if len(routes) >= count:
                    break
        routes.sort(key=lambda r: r.duration_s)
    return routes[:count]


def get_routes(origin: LatLon, dest: LatLon, count: int = 3) -> list[RouteGeometry]:
    """Up to ``count`` distinct routes, fastest first. Cached for 30 minutes."""
    if haversine_m(origin, dest) < 500:
        raise NoRouteError("Origin and destination are the same place.")
    key = f"routes:{origin[0]:.4f},{origin[1]:.4f}:{dest[0]:.4f},{dest[1]:.4f}:{count}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    routes = _generate(origin, dest, count)
    if not routes:
        raise RoutingError("No route found.")
    cache.set(key, routes, ROUTE_CACHE_SECONDS)
    return routes
