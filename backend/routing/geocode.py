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


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
_STATE_NAMES = {v.lower(): v for v in US_STATES.values()}


def split_place_and_state(query: str) -> tuple[str, str | None]:
    """'Newark, NJ' / 'Newark NJ' / 'Newark, New Jersey' -> ('Newark', 'New Jersey')."""
    head, sep, tail = query.partition(",")
    if sep:
        state = _as_state(tail.strip().rstrip("."))
        return (head.strip(), state) if state else (head.strip(), None)
    tokens = query.split()
    for n in (1, 2):  # trailing abbreviation or two-word state name
        if len(tokens) > n:
            state = _as_state(" ".join(tokens[-n:]))
            if state:
                return " ".join(tokens[:-n]), state
    return query, None


def _as_state(text: str) -> str | None:
    return US_STATES.get(text.upper()) or _STATE_NAMES.get(text.lower())


def _open_meteo(query: str, limit: int) -> list[dict]:
    """Open-Meteo geocoder: US matches first (this is a US trucking tool), then the rest of the world."""
    name, state = split_place_and_state(query)

    def search(country: str | None) -> list[dict]:
        params = {"name": name, "count": 10, "language": "en", "format": "json"}
        if country:
            params["countryCode"] = country
        out = []
        for r in _get(settings.OPEN_METEO_GEOCODING_URL, params).get("results", []):
            label = ", ".join(dict.fromkeys(filter(None, [r.get("name"), r.get("admin1"), r.get("country")])))
            out.append({"label": label, "lat": round(r["latitude"], 6), "lon": round(r["longitude"], 6), "_admin1": r.get("admin1")})
        return out

    us = search("US")
    if state:
        us = [r for r in us if r["_admin1"] == state] + [r for r in us if r["_admin1"] != state]
    results = us[:limit]
    if len(results) < limit:
        seen = {(r["lat"], r["lon"]) for r in results}
        results += [r for r in search(None) if (r["lat"], r["lon"]) not in seen][: limit - len(results)]
    return [{k: v for k, v in r.items() if k != "_admin1"} for r in results]
