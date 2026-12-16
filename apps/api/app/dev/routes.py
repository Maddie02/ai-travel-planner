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
from app.schemas.common import Interest, ResponseModel
from app.schemas.itinerary import Destination, GenerateTripRequest, utc_today
from app.services.ai.base import PlanSelection
from app.services.ai.context import FULL_DAY_MINUTES, build_planning_context
from app.services.places import Candidate, fetch_candidates, resolve_city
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
    """Trip preferences for the dev page. Dates are generated; every day is a full day."""

    city_id: str
    days: int
    interests: list[str]
    pace: str
    traveler_type: str = "couple"
    adult_count: int = 2
    children_ages: list[int] = []
    budget: str = "mid_range"
    transport: str = "walking"
    special_requests: str | None = None


class PlannedStop(ResponseModel):
    ref: str
    name: str | None  # None = the AI used a ref that is not a candidate.
    category: str | None
    duration_minutes: int
    reason: str


class PlannedDay(ResponseModel):
    day_number: int
    theme: str
    target: str
    stops: list[PlannedStop]
    lunch: str | None


class DevPlanResponse(ResponseModel):
    provider: str
    model: str
    seconds: float
    candidate_count: int
    requests: TripRequests
    requested_found: list[str]  # "Prado Museum -> Prado Museum", "beach -> Pane e Pomodoro"
    days: list[PlannedDay]
    unmet_requests: list[str]
    raw: PlanSelection


@router.post("/plan", response_model=DevPlanResponse)
async def debug_plan(
    body: DevPlanRequest, geoapify: GeoapifyDep, planner: PlannerDep
) -> DevPlanResponse:
    """Run candidates (#37) + AI selection (#38). The real validation/scheduling comes later."""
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

    # Until the day windows exist (#40), every day is a full 09:00-19:00 day.
    day_minutes = [(start + timedelta(days=i), FULL_DAY_MINUTES) for i in range(body.days)]
    context = build_planning_context(request, city, candidates, day_minutes)
    by_ref = {c.ref: c for c in context.candidates}
    targets = {d.day_number: f"{d.target_min_stops}-{d.target_max_stops}" for d in context.days}

    started = time.perf_counter()
    selection = await planner.select_places(context)
    seconds = round(time.perf_counter() - started, 1)

    days = []

    for day in selection.days:
        stops = [
            PlannedStop(
                ref=stop.ref,
                name=by_ref[stop.ref].name if stop.ref in by_ref else None,
                category=by_ref[stop.ref].category.value if stop.ref in by_ref else None,
                duration_minutes=stop.duration_minutes,
                reason=stop.reason,
            )
            for stop in day.stops
        ]
        lunch = None

        if day.lunch_ref:
            lunch = (
                by_ref[day.lunch_ref].name
                if day.lunch_ref in by_ref
                else f"UNKNOWN {day.lunch_ref}"
            )

        days.append(
            PlannedDay(
                day_number=day.day_number,
                theme=day.theme,
                target=targets.get(day.day_number, "?"),
                stops=stops,
                lunch=lunch,
            )
        )

    return DevPlanResponse(
        provider=planner.name,
        model=planner.model,
        seconds=seconds,
        candidate_count=len(candidates),
        requests=requests,
        requested_found=[f"{c.requested_for} -> {c.name}" for c in candidates if c.requested_for],
        days=days,
        unmet_requests=selection.unmet_requests,
        raw=selection,
    )
