"""Straight-line distances and rough travel estimates between two coordinates.

Pure math, no network calls. Used for:
- candidate ranking and duplicate detection (`places.py`),
- ordering a day's stops and estimating travel times (`schedule.py`),
- the fallback travel estimate when routing is unavailable (#41).

Rules come from docs/AI_PLANNING_ARCHITECTURE.md ("Travel estimates for ordering and
fallback"). These are estimates only; they are never presented as real routes or live times.
"""

import math

from app.schemas.common import Transport

EARTH_RADIUS_KM = 6371.0  # Mean Earth radius.

# Real streets are never a straight line; inflate straight-line distances by 30%.
DETOUR_FACTOR = 1.3

# Average door-to-door speeds per transport mode, in km/h. Deliberately conservative:
# public transport and driving include waiting, traffic, and parking.
SPEED_KMH: dict[Transport, float] = {
    Transport.WALKING: 4.5,
    Transport.PUBLIC_TRANSPORT: 15.0,
    Transport.DRIVING: 25.0,
}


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
) -> tuple[int, int]:
    """Rough travel time and distance for one leg, without calling a routing service.

    Formula: straight-line distance x `DETOUR_FACTOR` (1.3), travelled at the mode's
    `SPEED_KMH`. Minutes are rounded up so travel is never underestimated.

    Args:
        lat1, lon1: Start point in decimal degrees.
        lat2, lon2: End point in decimal degrees.
        transport: The traveler's transport choice; selects the speed.

    Returns:
        `(minutes, meters)`: estimated travel time (whole minutes, rounded up) and the
        detour-adjusted distance (whole meters). `(0, 0)` for identical points.

    Example:
        Two places 1 km apart, walking: 1.0 km x 1.3 = 1.3 km at 4.5 km/h = 17.3 min,
        so the result is `(18, 1300)`.
    """
    km = haversine_km(lat1, lon1, lat2, lon2) * DETOUR_FACTOR
    minutes = math.ceil(km / SPEED_KMH[transport] * 60)

    return minutes, round(km * 1000)
