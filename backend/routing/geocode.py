"""Place search for the origin/destination inputs (Photon, OSM-based, no key)."""
from __future__ import annotations

import hashlib
import logging
import re

import requests
from django.conf import settings
from django.core.cache import cache

LATLON_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


logger = logging.getLogger(__name__)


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

    key = "geo:" + hashlib.sha1(f"{query.lower()}:{limit}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        results = _photon(query, limit)
    except (requests.RequestException, ValueError, KeyError) as exc:
        # Public Photon sometimes refuses datacenter IPs; fall back to Open-Meteo's geocoder.
        logger.warning("Photon geocoding failed (%s); falling back to Open-Meteo", exc)
        try:
            results = _open_meteo(query, limit)
        except (requests.RequestException, ValueError, KeyError) as exc2:
            logger.error("Open-Meteo geocoding failed: %s", exc2)
            raise GeocodeError("Place search is unavailable right now. You can also type lat,lon.") from exc2
    if not results:
        return []
    cache.set(key, results, 24 * 3600)
    return results


def _get(url: str, params: dict) -> dict:
    resp = requests.get(
        url, params=params, headers={"User-Agent": settings.UPSTREAM_USER_AGENT}, timeout=settings.UPSTREAM_TIMEOUT_S
    )
    resp.raise_for_status()
    return resp.json()


def _photon(query: str, limit: int) -> list[dict]:
    results = []
    for f in _get(settings.PHOTON_URL, {"q": query, "limit": limit, "lang": "en"}).get("features", []):
        lon, lat = f["geometry"]["coordinates"][:2]
        label = _label(f.get("properties", {}))
        if label:
            results.append({"label": label, "lat": round(lat, 6), "lon": round(lon, 6)})
    return results


def _open_meteo(query: str, limit: int) -> list[dict]:
    data = _get(settings.OPEN_METEO_GEOCODING_URL, {"name": query, "count": limit, "language": "en", "format": "json"})
    results = []
    for r in data.get("results", []):
        label = ", ".join(dict.fromkeys(filter(None, [r.get("name"), r.get("admin1"), r.get("country")])))
        results.append({"label": label, "lat": round(r["latitude"], 6), "lon": round(r["longitude"], 6)})
    return results
