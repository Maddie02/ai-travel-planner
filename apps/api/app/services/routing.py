"""Per-day routing with a straight-line fallback (#41).

Replaces a day's estimated legs with real Geoapify Routing legs (time, distance, route line),
then fits the day into its window. Routing is best-effort: any failure keeps the stops,
uses the straight-line estimates, and adds a day warning. It never fails the trip.

Rules (docs/AI_PLANNING_ARCHITECTURE.md, Scheduling):
- Route **before** trimming: every stop the LLM picked is routed, then `fit_day` trims once
  with real times, so no stop is dropped because of a rough estimate.
- Request mode per leg:
  - walking -> `walk`;
  - public transport -> `approximated_transit` (Geoapify walks short hops itself; a leg is
    `public_transport` only if it contains a transit step);
  - driving -> `drive`, except legs the estimate marks as walked (short hops) -> `walk`.
  Consecutive legs with the same request mode share one call.
- No overheads are added to routed times; the 15-minute slot rounding absorbs waiting and
  parking.
- Never the Route Matrix API (quota cost). Routing costs 1 credit per leg.
"""

import asyncio
import logging
import math
from itertools import groupby
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.exceptions import AppError
from app.schemas.common import LegSource, Transport
from app.services.geoapify import GeoapifyClient
from app.services.schedule import DayPlan, ScheduledDay, ScheduledLeg, ScheduledStop, fit_day

logger = logging.getLogger(__name__)

ROUTING_PATH = "/v1/routing"

# Geoapify routing mode per leg travel mode.
GEOAPIFY_MODE: dict[Transport, str] = {
    Transport.WALKING: "walk",
    Transport.PUBLIC_TRANSPORT: "approximated_transit",
    Transport.DRIVING: "drive",
}


class RoutingFailedError(Exception):
    """Internal: a routing call failed or returned something unusable."""


async def route_trip(
    geoapify: GeoapifyClient, plans: list[DayPlan], transport: Transport
) -> list[ScheduledDay]:
    """Route and fit every day in parallel. Never raises for routing problems."""
    return list(await asyncio.gather(*(route_day(geoapify, plan, transport) for plan in plans)))


async def route_day(geoapify: GeoapifyClient, plan: DayPlan, transport: Transport) -> ScheduledDay:
    """Route one planned day and fit it into its window.

    Days with fewer than two stops make no call. On any routing failure the day is fitted
    with its straight-line legs and gets a warning; the route line is then omitted.
    """
    if len(plan.stops) < 2:
        return fit_day(plan)

    try:
        legs = await _routed_legs(geoapify, plan, transport)
    except RoutingFailedError:
        warning = (
            f"Day {plan.day_number}: travel times are rough estimates because routing "
            "was unavailable."
        )

        return fit_day(plan, warnings=[warning])

    return fit_day(plan, legs)


async def _routed_legs(
    geoapify: GeoapifyClient, plan: DayPlan, transport: Transport
) -> list[ScheduledLeg]:
    """Real legs for the whole day, one Geoapify call per run of same-mode legs."""
    request_modes = [_request_mode(leg, transport) for leg in plan.legs]
    calls = []
    first = 0

    for mode, group in groupby(request_modes):
        count = len(list(group))
        stops = plan.stops[first : first + count + 1]  # A run of n legs has n + 1 stops.
        calls.append(_route_run(geoapify, stops, mode))
        first += count

    runs = await asyncio.gather(*calls)

    return [leg for run in runs for leg in run]


def _request_mode(estimated: ScheduledLeg, transport: Transport) -> Transport:
    """Driving days walk the hops the estimate walks; other modes route the whole day."""
    if transport == Transport.DRIVING:
        return estimated.mode

    return transport


async def _route_run(
    geoapify: GeoapifyClient, stops: list[ScheduledStop], mode: Transport
) -> list[ScheduledLeg]:
    waypoints = "|".join(f"{s.candidate.latitude},{s.candidate.longitude}" for s in stops)
    params = {
        "waypoints": waypoints,
        "mode": GEOAPIFY_MODE[mode],
        "format": "geojson",
        "details": "instruction_details",
    }

    try:
        body = await geoapify.get(ROUTING_PATH, params)
    except AppError as exc:
        # Includes HTTP 400 "No path could be found", timeouts, and quota limits.
        logger.warning("Routing (%s) failed: %s", params["mode"], exc.code)
        raise RoutingFailedError from None

    try:
        return _parse_legs(body, stops, mode)
    except (KeyError, IndexError, TypeError, ValueError, ValidationError):
        logger.warning("Routing (%s) returned an unusable response", params["mode"])
        raise RoutingFailedError from None


class _GeoLeg(BaseModel):
    distance: float
    time: float
    steps: list[dict[str, Any]] = []


def _parse_legs(
    body: dict[str, Any], stops: list[ScheduledStop], mode: Transport
) -> list[ScheduledLeg]:
    """Map a Geoapify GeoJSON routing response to one `ScheduledLeg` per pair of stops."""
    feature = body["features"][0]
    lines = feature["geometry"]["coordinates"]
    legs = [_GeoLeg.model_validate(leg) for leg in feature["properties"]["legs"]]
    expected = len(stops) - 1

    if len(legs) != expected or len(lines) != expected:
        raise ValueError("Routing returned a different number of legs than requested.")

    result = []

    for leg, line, (a, b) in zip(legs, lines, zip(stops, stops[1:], strict=False), strict=True):
        if leg.distance < 0 or leg.time < 0:
            raise ValueError("Negative distance or time.")

        result.append(
            ScheduledLeg(
                from_place_id=a.candidate.place_id,
                to_place_id=b.candidate.place_id,
                mode=_leg_mode(leg, mode),
                duration_minutes=math.ceil(leg.time / 60),
                distance_meters=round(leg.distance),
                source=LegSource.ROUTING,
                geometry=[(float(lon), float(lat)) for lon, lat, *_ in line],
            )
        )

    return result


def _leg_mode(leg: _GeoLeg, requested: Transport) -> Transport:
    """Transit routes that never board a vehicle are walks."""
    if requested != Transport.PUBLIC_TRANSPORT:
        return requested

    rides = any(
        str((step.get("instruction") or {}).get("type", "")).startswith("Transit")
        for step in leg.steps
    )

    return Transport.PUBLIC_TRANSPORT if rides else Transport.WALKING
