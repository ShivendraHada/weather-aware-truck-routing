"""Place search for the origin/destination inputs (Photon, OSM-based, no key)."""
from __future__ import annotations

import re

import requests
from django.conf import settings
from django.core.cache import cache

LATLON_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


class GeocodeError(Exception):
    pass


def _label(props: dict) -> str:
    primary = props.get("name") or " ".join(filter(None, [props.get("housenumber"), props.get("street")]))
    locality = props.get("city") if props.get("city") and props.get("city") != primary else None
    parts = [primary, locality, props.get("state"), props.get("country")]
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return ", ".join(seen)


def search(query: str, limit: int = 6) -> list[dict]:
    query = query.strip()
    if len(query) < 2:
        return []
    m = LATLON_RE.match(query)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [{"label": f"{lat:.4f}, {lon:.4f}", "lat": lat, "lon": lon}]

    key = f"geo:{query.lower()}:{limit}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        resp = requests.get(
            settings.PHOTON_URL,
            params={"q": query, "limit": limit, "lang": "en"},
            headers={"User-Agent": settings.UPSTREAM_USER_AGENT},
            timeout=settings.UPSTREAM_TIMEOUT_S,
        )
        resp.raise_for_status()
        features = resp.json().get("features", [])
    except (requests.RequestException, ValueError) as exc:
        raise GeocodeError("Place search is unavailable right now.") from exc

    results = []
    for f in features:
        lon, lat = f["geometry"]["coordinates"][:2]
        label = _label(f.get("properties", {}))
        if label:
            results.append({"label": label, "lat": round(lat, 6), "lon": round(lon, 6)})
    cache.set(key, results, 24 * 3600)
    return results
