"""Straight-line distances and rough travel estimates between two coordinates.

Pure math, no network calls. Used for:
- candidate ranking and duplicate detection (`places.py`),
- ordering a day's stops and estimating travel times (`schedule.py`),
- the fallback travel estimate when routing is unavailable (#41).

Rules come from docs/AI_PLANNING_ARCHITECTURE.md ("Travel estimates for ordering and
fallback"). These are estimates only; they are never presented as real routes or live times.
"""

import math
from typing import NamedTuple

from app.schemas.common import Transport

EARTH_RADIUS_KM = 6371.0  # Mean Earth radius.

# Calibrated against Geoapify Routing (Madrid, Paris, Barcelona, Rome; 38 legs of
# 0.3-3.6 km between real attractions): median walking route / straight line = 1.32,
# median Geoapify walking speed = 3.9 km/h. See docs/AI_PLANNING_ARCHITECTURE.md.

# Real streets are never a straight line; inflate straight-line distances by 30%.
DETOUR_FACTOR = 1.3

# Average moving speed per transport mode, in km/h (city traffic, stops included).
SPEED_KMH: dict[Transport, float] = {
    Transport.WALKING: 4.0,  # Relaxed sightseeing pace.
    Transport.PUBLIC_TRANSPORT: 15.0,
    Transport.DRIVING: 25.0,
}

# Fixed time per leg on top of the ride itself:
# - public transport: walk to the stop + wait + walk from the stop (~5 + 5 + 5 min);
# - driving: find parking + walk to the entrance.
# Tunable guesses; real routing (#41) replaces them when available.
OVERHEAD_MINUTES: dict[Transport, int] = {
    Transport.WALKING: 0,
    Transport.PUBLIC_TRANSPORT: 15,
    Transport.DRIVING: 10,
}


class TravelEstimate(NamedTuple):
    minutes: int  # Whole minutes, rounded up.
    meters: int  # Detour-adjusted distance.
    mode: Transport  # How this leg is actually travelled (may be walking; see below).


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle ("as the crow flies") distance between two points, in kilometers.

    Uses the haversine formula, which treats the Earth as a sphere. That is accurate to
    well under 1% at city scale, which is more than enough for ordering and estimates.

    Args:
        lat1, lon1: First point in decimal degrees.
        lat2, lon2: Second point in decimal degrees.

    Returns:
        Distance in kilometers (0.0 for identical points).

    Example:
        >>> round(haversine_km(38.7077, -9.1365, 38.7223, -9.1393), 2)  # Within Lisbon
        1.64
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2

    return EARTH_RADIUS_KM * 2 * math.asin(math.sqrt(h))


def estimate_travel(
    lat1: float, lon1: float, lat2: float, lon2: float, transport: Transport
) -> TravelEstimate:
    """Rough door-to-door travel time and distance for one leg, without a routing service.

    Distance: straight line x `DETOUR_FACTOR` (1.3).

    Time: whichever is faster, like a real traveler would choose:
    - walking: distance at 4.0 km/h;
    - the chosen transport: `OVERHEAD_MINUTES` + distance at its `SPEED_KMH`.

    So with public transport, short hops (up to ~1.4 km estimated distance) are walked,
    because walking to a stop and waiting would take longer; with driving, below ~0.8 km.
    Ties go to walking. Minutes are rounded up so travel is never underestimated.

    Args:
        lat1, lon1: Start point in decimal degrees.
        lat2, lon2: End point in decimal degrees.
        transport: The traveler's transport choice.

    Returns:
        `TravelEstimate(minutes, meters, mode)`; `mode` is `walking` when walking wins.
        `(0, 0, walking)` for identical points.

    Example:
        Places 1 km apart (1.3 km after the detour factor):
        - walking: 19.5 min -> `(20, 1300, walking)`;
        - public transport: walk 20 vs 15 + 6 = 21 -> `(20, 1300, walking)`;
        - driving: walk 20 vs 10 + 4 = 14 -> `(14, 1300, driving)`.
    """
    km = haversine_km(lat1, lon1, lat2, lon2) * DETOUR_FACTOR
    meters = round(km * 1000)
    walk = _ride_minutes(km, Transport.WALKING)

    if transport == Transport.WALKING:
        return TravelEstimate(walk, meters, Transport.WALKING)

    ride = OVERHEAD_MINUTES[transport] + _ride_minutes(km, transport)

    if walk <= ride:
        return TravelEstimate(walk, meters, Transport.WALKING)

    return TravelEstimate(ride, meters, transport)


def _ride_minutes(km: float, transport: Transport) -> int:
    return math.ceil(km / SPEED_KMH[transport] * 60)
