"""Developer-only tools. Registered only when ENVIRONMENT=local (see app/main.py).

Not part of the public API contract: excluded from OpenAPI so FE types are unaffected.
"""

import time
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from app.api.deps import GeoapifyDep, PlannerDep
from app.schemas.common import Interest, LegSource, ResponseModel
from app.schemas.itinerary import Destination, GenerateTripRequest, utc_today
from app.services.ai.context import build_planning_context
from app.services.ai.validation import (
    ValidatedDay,
    ValidatedSelection,
    select_validated_places,
)
from app.services.places import Candidate, fetch_candidates, resolve_city
from app.services.routing import route_trip
from app.services.schedule import (
    ScheduledDay,
    ScheduledLeg,
    day_windows,
    lunch_minutes,
    plan_trip,
)
from app.services.trip_requests import TripRequests

router = APIRouter(prefix="/dev", tags=["dev"], include_in_schema=False)

PAGE = Path(__file__).parent / "places_page.html"


class CandidatesDebugResponse(ResponseModel):
    city: Destination
    candidates: list[Candidate]


@router.get("/places", response_class=HTMLResponse)
async def places_page() -> str:
    """Small test page for city search + candidate places."""
    return PAGE.read_text(encoding="utf-8")


@router.get("/candidates", response_model=CandidatesDebugResponse)
async def debug_candidates(
    city_id: Annotated[str, Query(min_length=1)],
    interests: Annotated[list[Interest], Query(min_length=1)],
    geoapify: GeoapifyDep,
) -> CandidatesDebugResponse:
    """Run the real candidate fetch (#37) for a city and interests."""
    city = await resolve_city(geoapify, city_id)
    candidates = await fetch_candidates(geoapify, city, list(dict.fromkeys(interests)))

    return CandidatesDebugResponse(city=city, candidates=candidates)


class DevPlanRequest(ResponseModel):
    """Trip preferences for the dev page. Dates are generated (start in 30 days)."""

    city_id: str
    days: int
    arrival_time: str | None = None
    departure_time: str | None = None
    interests: list[str]
    pace: str
    traveler_type: str = "couple"
    adult_count: int = 2
    children_ages: list[int] = []
    budget: str = "mid_range"
    transport: str = "walking"
    special_requests: str | None = None


class TimelineStop(ResponseModel):
    start: str
    end: str
    ref: str
    name: str
    category: str
    duration_minutes: int
    is_meal_stop: bool
    travel_before: str | None  # "18 min walking, ~1.3 km (route)"
    reason: str


class PlannedDay(ResponseModel):
    day_number: int
    theme: str
    window: str
    target: str
    selected: int  # Main stops the AI picked (before scheduling).
    lunch: str | None
    timeline: list[TimelineStop]
    routed: bool  # True if every leg came from Geoapify Routing (route line available).
    warnings: list[str]


class DevPlanResponse(ResponseModel):
    provider: str
    model: str
    seconds: float
    routing_seconds: float
    candidate_count: int
    requests: TripRequests
    requested_found: list[str]  # "Prado Museum -> Prado Museum", "beach -> Pane e Pomodoro"
    days: list[PlannedDay]
    warnings: list[str]
    raw: ValidatedSelection


@router.post("/plan", response_model=DevPlanResponse)
async def debug_plan(
    body: DevPlanRequest, geoapify: GeoapifyDep, planner: PlannerDep
) -> DevPlanResponse:
    """Candidates (#37, #61) + validated AI selection (#38, #39) + schedule (#40) + routing
    (#41).
    """
    start = utc_today() + timedelta(days=30)

    try:
        request = GenerateTripRequest.model_validate(
            {
                **body.model_dump(exclude={"days"}),
                "start_date": start,
                "end_date": start + timedelta(days=body.days - 1),
            }
        )
    except ValidationError as exc:
        # Same 422 `validation_error` response as the real endpoints.
        raise RequestValidationError(exc.errors()) from None

    city = await resolve_city(geoapify, request.city_id)
    requests = TripRequests()

    if request.special_requests:
        requests = await planner.extract_requests(request.special_requests, city.name)

    candidates = await fetch_candidates(geoapify, city, request.interests, requests)

    windows = day_windows(
        request.start_date, request.end_date, request.arrival_time, request.departure_time
    )
    day_minutes = [(window.date, window.minutes) for window in windows]
    context = build_planning_context(request, city, candidates, day_minutes)
    targets = {d.day_number: f"{d.target_min_stops}-{d.target_max_stops}" for d in context.days}

    started = time.perf_counter()
    selection = await select_validated_places(planner, context)
    seconds = round(time.perf_counter() - started, 1)

    plans = plan_trip(
        selection, windows, request.transport, lunch_minutes(request.pace, request.budget)
    )
    started = time.perf_counter()
    scheduled = await route_trip(geoapify, plans, request.transport)
    routing_seconds = round(time.perf_counter() - started, 1)
    selected = {day.day_number: day for day in selection.days}
    days = [
        _planned_day(day, targets.get(day.day_number, "?"), selected.get(day.day_number))
        for day in scheduled
    ]

    return DevPlanResponse(
        provider=planner.name,
        model=planner.model,
        seconds=seconds,
        routing_seconds=routing_seconds,
        candidate_count=len(candidates),
        requests=requests,
        requested_found=[f"{c.requested_for} -> {c.name}" for c in candidates if c.requested_for],
        days=days,
        warnings=selection.warnings,
        raw=selection,
    )


def _planned_day(day: ScheduledDay, target: str, chosen: ValidatedDay | None) -> PlannedDay:
    timeline = []

    for index, stop in enumerate(day.stops):
        leg = day.legs[index - 1] if index > 0 else None
        timeline.append(
            TimelineStop(
                start=stop.start_time,
                end=stop.end_time,
                ref=stop.candidate.ref,
                name=stop.candidate.name,
                category=stop.candidate.category.value,
                duration_minutes=stop.duration_minutes,
                is_meal_stop=stop.is_meal_stop,
                travel_before=_travel_text(leg) if leg else None,
                reason=stop.reason,
            )
        )

    return PlannedDay(
        day_number=day.day_number,
        theme=day.theme,
        window=f"{day.window.start_time}-{day.window.end_time}",
        target=target,
        selected=len(chosen.stops) if chosen else 0,
        lunch=chosen.lunch.name if chosen and chosen.lunch else None,
        timeline=timeline,
        routed=day.route_lines is not None,
        warnings=day.warnings,
    )


def _travel_text(leg: ScheduledLeg) -> str:
    mode = leg.mode.value.replace("_", " ")

    source = "route" if leg.source == LegSource.ROUTING else "estimate"

    return f"{leg.duration_minutes} min {mode}, ~{leg.distance_meters / 1000:.1f} km ({source})"
