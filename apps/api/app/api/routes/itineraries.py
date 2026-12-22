from typing import Any

from fastapi import APIRouter

from app.api.deps import GeoapifyDep, PlannerDep
from app.schemas.error import ErrorResponse
from app.schemas.itinerary import GenerateTripRequest, GenerateTripResponse
from app.services.planner import generate_trip

router = APIRouter(prefix="/api/itineraries", tags=["itineraries"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": ErrorResponse,
        "description": "`city_not_found` or `no_places_found`.",
    },
    422: {
        "model": ErrorResponse,
        "description": "Invalid input (`validation_error`); `details` has field-level errors.",
    },
    500: {"model": ErrorResponse, "description": "`configuration_error` or `internal_error`."},
    502: {"model": ErrorResponse, "description": "`upstream_error` or `llm_invalid_output`."},
    503: {"model": ErrorResponse, "description": "`upstream_unavailable`."},
}


@router.post("/generate", response_model=GenerateTripResponse, responses=ERROR_RESPONSES)
async def generate_itinerary(
    request: GenerateTripRequest, geoapify: GeoapifyDep, planner: PlannerDep
) -> GenerateTripResponse:
    """Generate a day-by-day itinerary for a single city (1–5 days)."""
    return await generate_trip(request, geoapify, planner)
