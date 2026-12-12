from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.schemas.destinations import CitySearchResponse
from app.schemas.error import ErrorResponse
from app.services.destinations import search_cities

router = APIRouter(prefix="/api/destinations", tags=["destinations"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Invalid query (`validation_error`)."},
    502: {"model": ErrorResponse, "description": "Provider error (`upstream_error`)."},
    503: {"model": ErrorResponse, "description": "Provider unavailable (`upstream_unavailable`)."},
}


@router.get("/search", response_model=CitySearchResponse, responses=ERROR_RESPONSES)
def search_destinations(
    q: Annotated[str, Query(min_length=2, max_length=100, description="City name prefix.")],
) -> CitySearchResponse:
    """Search cities by name. Returns up to 5 results."""
    return search_cities(q)
