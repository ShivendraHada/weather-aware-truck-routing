"""Simplified US hours-of-service model for ETA estimation.

Rules applied (property-carrying driver, FMCSA 395.3, simplified):
* a 30-minute break is required after 8 cumulative hours of driving;
* a 10-hour off-duty rest is required after 11 hours of driving (this also resets the break clock).

Breaks are inserted only *between* driving stretches, never at the very end of a trip.
Fuel stops, loading time and other on-duty time are not modelled.
"""
from __future__ import annotations

BREAK_AFTER_S = 8 * 3600
BREAK_LEN_S = 30 * 60
DRIVE_LIMIT_S = 11 * 3600
REST_LEN_S = 10 * 3600


def elapsed_with_breaks(driving_s: float) -> float:
    """Wall-clock seconds needed to complete ``driving_s`` seconds of driving."""
    elapsed, remaining = 0.0, max(0.0, driving_s)
    since_break = since_rest = 0.0
    while remaining > 0:
        chunk = min(remaining, BREAK_AFTER_S - since_break, DRIVE_LIMIT_S - since_rest)
        elapsed += chunk
        remaining -= chunk
        since_break += chunk
        since_rest += chunk
        if remaining <= 0:
            break
        if since_rest >= DRIVE_LIMIT_S:
            elapsed += REST_LEN_S
            since_rest = since_break = 0.0
        elif since_break >= BREAK_AFTER_S:
            elapsed += BREAK_LEN_S
            since_break = 0.0
    return elapsed
