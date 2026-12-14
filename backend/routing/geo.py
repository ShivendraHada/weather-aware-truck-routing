"""Small geometry helpers (no third-party deps). Coordinates are (lat, lon) degrees."""
from __future__ import annotations

import bisect
import math
from typing import Sequence

EARTH_RADIUS_M = 6_371_008.8
METERS_PER_MILE = 1609.344

LatLon = tuple[float, float]


def haversine_m(a: LatLon, b: LatLon) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def decode_polyline(encoded: str, precision: int = 6) -> list[LatLon]:
    """Decode a Google/OSRM encoded polyline (precision 5 or 6)."""
    factor = 10 ** precision
    coords: list[LatLon] = []
    index = lat = lon = 0
    while index < len(encoded):
        for axis in (0, 1):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / factor, lon / factor))
    return coords


def _project(p: LatLon, ref_lat: float) -> tuple[float, float]:
    """Equirectangular projection to metres around ``ref_lat`` (fine for tolerance maths)."""
    return (
        math.radians(p[1]) * EARTH_RADIUS_M * math.cos(math.radians(ref_lat)),
        math.radians(p[0]) * EARTH_RADIUS_M,
    )


def simplify(points: Sequence[LatLon], tolerance_m: float) -> list[LatLon]:
    """Iterative Ramer-Douglas-Peucker. Keeps first/last points."""
    n = len(points)
    if n < 3:
        return list(points)
    ref_lat = points[n // 2][0]
    xy = [_project(p, ref_lat) for p in points]
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi <= lo + 1:
            continue
        (x1, y1), (x2, y2) = xy[lo], xy[hi]
        dx, dy = x2 - x1, y2 - y1
        seg_len2 = dx * dx + dy * dy
        best_d, best_i = -1.0, lo
        for i in range(lo + 1, hi):
            px, py = xy[i]
            if seg_len2 == 0:
                d = math.hypot(px - x1, py - y1)
            else:
                t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len2))
                d = math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
            if d > best_d:
                best_d, best_i = d, i
        if best_d > tolerance_m:
            keep[best_i] = True
            stack.append((lo, best_i))
            stack.append((best_i, hi))
    return [p for p, k in zip(points, keep) if k]


class Polyline:
    """A path with cumulative distance (metres) so we can ask 'where is mile X?'.

    Cumulative distances are rescaled to ``total_m`` (the routing engine's own
    distance) so that distance-along-route agrees with the engine's step data.
    """

    def __init__(self, points: Sequence[LatLon], total_m: float | None = None):
        if len(points) < 2:
            raise ValueError("a path needs at least two points")
        self.points = list(points)
        cum = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            cum.append(cum[-1] + haversine_m(a, b))
        raw_total = cum[-1] or 1.0
        scale = (total_m / raw_total) if total_m else 1.0
        self.cum_m = [c * scale for c in cum]
        self.total_m = self.cum_m[-1]

    def point_at(self, dist_m: float) -> LatLon:
        d = max(0.0, min(self.total_m, dist_m))
        i = bisect.bisect_right(self.cum_m, d) - 1
        i = min(i, len(self.points) - 2)
        seg = self.cum_m[i + 1] - self.cum_m[i]
        t = 0.0 if seg == 0 else (d - self.cum_m[i]) / seg
        a, b = self.points[i], self.points[i + 1]
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    def slice(self, start_m: float, end_m: float) -> list[LatLon]:
        """Sub-path between two distances, with interpolated end points."""
        start_m = max(0.0, min(self.total_m, start_m))
        end_m = max(start_m, min(self.total_m, end_m))
        out = [self.point_at(start_m)]
        lo = bisect.bisect_right(self.cum_m, start_m)
        hi = bisect.bisect_left(self.cum_m, end_m)
        out.extend(self.points[lo:hi])
        out.append(self.point_at(end_m))
        return out

    def min_distance_m(self, p: LatLon, stride: int = 1) -> float:
        """Approximate distance from ``p`` to the nearest (sampled) vertex."""
        return min(haversine_m(p, q) for q in self.points[::stride])


def offset_point(origin: LatLon, bearing_deg: float, distance_m: float) -> LatLon:
    """Point reached from ``origin`` going ``distance_m`` along ``bearing_deg``."""
    br = math.radians(bearing_deg)
    lat1, lon1 = math.radians(origin[0]), math.radians(origin[1])
    ang = distance_m / EARTH_RADIUS_M
    lat2 = math.asin(math.sin(lat1) * math.cos(ang) + math.cos(lat1) * math.sin(ang) * math.cos(br))
    lon2 = lon1 + math.atan2(math.sin(br) * math.sin(ang) * math.cos(lat1), math.cos(ang) - math.sin(lat1) * math.sin(lat2))
    return (math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180)


def bearing_deg(a: LatLon, b: LatLon) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def interp_piecewise(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    """Linear interpolation on monotonically increasing ``xs`` (clamped at both ends)."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect.bisect_right(xs, x) - 1
    span = xs[i + 1] - xs[i]
    t = 0.0 if span == 0 else (x - xs[i]) / span
    return ys[i] + (ys[i + 1] - ys[i]) * t
