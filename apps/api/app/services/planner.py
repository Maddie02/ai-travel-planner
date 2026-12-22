"""Trip generation: the full flow behind POST /api/itineraries/generate (#42).

Flow (docs/AI_PLANNING_ARCHITECTURE.md, Generation Flow):

1. resolve the city (`404 city_not_found`);
2. compute the day windows; if no day has any time, return the empty days right away;
3. understand the special requests (best effort);
4. fetch candidate places (`404 no_places_found`);
5. let the LLM select and group places, validated with one retry (`502 llm_invalid_output`);
6. plan each day (order, lunch), route it, and fit it into its window;
7. assemble the response.

Partial problems (dropped stops, failed routing, unknown hours) become warnings in a `200`
response. Errors are raised as `AppError` by the step that detects them.
"""

import logging
import time
from collections.abc import Awaitable

from app.core.exceptions import AppError
from app.schemas.common import Transport
from app.schemas.itinerary import (
    Destination,
    GenerateTripRequest,
    GenerateTripResponse,
    GenerationMeta,
    ItineraryDay,
    RouteGeometry,
    TravelLeg,
    Visit,
)
from app.services.ai.base import AIPlannerProvider
from app.services.ai.context import build_planning_context
from app.services.ai.validation import ValidatedSelection, select_validated_places
from app.services.geoapify import GeoapifyClient
from app.services.places import Candidate, fetch_candidates, resolve_city
from app.services.routing import route_trip
from app.services.schedule import (
    DayWindow,
    ScheduledDay,
    ScheduledStop,
    day_windows,
    fit_day,
    lunch_minutes,
    plan_trip,
)
from app.services.trip_requests import TripRequests

logger = logging.getLogger(__name__)

OPENING_HOURS_WARNING = "Opening hours come from community map data and are not verified."
REQUESTS_UNAVAILABLE_WARNING = (
    "We couldn't look up the places in your special requests; they were still considered "
    "as preferences."
)


class _StepTimer:
    """Collects step durations for one log line (no keys, prompts, or user text)."""

    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.steps: list[str] = []

    async def run[T](self, name: str, step: Awaitable[T]) -> T:
        started = time.perf_counter()

        try:
            return await step
        finally:
            self.steps.append(f"{name} {time.perf_counter() - started:.1f}s")

    def log(self, outcome: str) -> None:
        total = time.perf_counter() - self.started
        logger.info("generate %s: %s, total %.1fs", outcome, ", ".join(self.steps), total)


async def generate_trip(
    request: GenerateTripRequest, geoapify: GeoapifyClient, planner: AIPlannerProvider
) -> GenerateTripResponse:
    """Generate a day-by-day itinerary. Raises `AppError` with the documented codes."""
    timer = _StepTimer()

    try:
        response = await _generate(request, geoapify, planner, timer)
    except AppError as exc:
        timer.log(f"failed ({exc.code})")
        raise

    timer.log("ok")

    return response


async def _generate(
    request: GenerateTripRequest,
    geoapify: GeoapifyClient,
    planner: AIPlannerProvider,
    timer: _StepTimer,
) -> GenerateTripResponse:
    city = await timer.run("city", resolve_city(geoapify, request.city_id))
    windows = day_windows(
        request.start_date, request.end_date, request.arrival_time, request.departure_time
    )

    if all(window.minutes == 0 for window in windows):
        # Nothing to plan (e.g. a one-day trip arriving in the evening): no candidates, no LLM.
        return _response(request, city, _empty_days(windows, request.transport), [], planner)

    warnings: list[str] = []
    requests = TripRequests()

    if request.special_requests:
        try:
            requests = await timer.run(
                "requests", planner.extract_requests(request.special_requests, city.name)
            )
        except AppError as exc:
            if exc.code == "configuration_error":
                raise

            logger.warning("Special-request extraction failed (%s); continuing", exc.code)
            warnings.append(REQUESTS_UNAVAILABLE_WARNING)

    candidates = await timer.run(
        "candidates", fetch_candidates(geoapify, city, request.interests, requests)
    )
    day_minutes = [(window.date, window.minutes) for window in windows]
    context = build_planning_context(request, city, candidates, day_minutes)
    selection = await timer.run("llm", select_validated_places(planner, context))
    warnings.extend(selection.warnings)

    plans = plan_trip(
        selection, windows, request.transport, lunch_minutes(request.pace, request.budget)
    )
    days = await timer.run("routing", route_trip(geoapify, plans, request.transport))

    by_id = {candidate.place_id: candidate for candidate in candidates}
    itinerary_days = [_itinerary_day(day, by_id) for day in days]

    if any(visit.opening_hours for day in itinerary_days for visit in day.visits):
        warnings.append(OPENING_HOURS_WARNING)

    return _response(request, city, itinerary_days, warnings, planner)


def _empty_days(windows: list[DayWindow], transport: Transport) -> list[ItineraryDay]:
    """Days without stops; each keeps its window warning."""
    nothing = ValidatedSelection(days=[], warnings=[])

    return [_itinerary_day(fit_day(plan), {}) for plan in plan_trip(nothing, windows, transport)]


def _response(
    request: GenerateTripRequest,
    city: Destination,
    days: list[ItineraryDay],
    warnings: list[str],
    planner: AIPlannerProvider,
) -> GenerateTripResponse:
    return GenerateTripResponse(
        destination=city,
        start_date=request.start_date,
        end_date=request.end_date,
        days=days,
        warnings=warnings,
        meta=GenerationMeta(llm_provider=planner.name, llm_model=planner.model),
    )


def _itinerary_day(day: ScheduledDay, by_id: dict[str, Candidate]) -> ItineraryDay:
    lines = day.route_lines

    return ItineraryDay(
        day_number=day.day_number,
        date=day.date,
        window_start=day.window.start_time,
        window_end=day.window.end_time,
        theme=day.theme or None,
        visits=[
            _visit(order, stop, by_id.get(stop.candidate.place_id))
            for order, stop in enumerate(day.stops, start=1)
        ],
        travel_legs=[
            TravelLeg(
                from_place_id=leg.from_place_id,
                to_place_id=leg.to_place_id,
                mode=leg.mode,
                source=leg.source,
                duration_minutes=leg.duration_minutes,
                distance_meters=leg.distance_meters,
            )
            for leg in day.legs
        ],
        route_geometry=RouteGeometry(coordinates=lines) if lines else None,
        warnings=day.warnings,
    )


def _visit(order: int, stop: ScheduledStop, details: Candidate | None) -> Visit:
    """Every scheduled stop is a candidate, so `details` is always found in practice."""
    place = stop.candidate

    return Visit(
        order=order,
        place_id=place.place_id,
        name=place.name,
        category=place.category,
        meal=stop.meal,
        latitude=place.latitude,
        longitude=place.longitude,
        address=details.address if details else None,
        start_time=stop.start_time,
        end_time=stop.end_time,
        duration_minutes=stop.duration_minutes,
        description=stop.reason,
        opening_hours=details.opening_hours if details else None,
        website=details.website if details else None,
    )
