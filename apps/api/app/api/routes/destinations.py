from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import StringConstraints

from app.api.deps import GeoapifyDep
from app.schemas.destinations import CitySearchResponse
from app.schemas.error import ErrorResponse
from app.services.destinations import search_cities

router = APIRouter(prefix="/api/destinations", tags=["destinations"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Invalid query (`validation_error`)."},
    500: {
        "model": ErrorResponse,
        "description": "`configuration_error` (Geoapify key missing or rejected).",
    },
    502: {"model": ErrorResponse, "description": "Provider error (`upstream_error`)."},
    503: {"model": ErrorResponse, "description": "Provider unavailable (`upstream_unavailable`)."},
}

SearchQuery = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=100),
    Query(description="City name or prefix, at least 2 characters."),
]


@router.get("/search", response_model=CitySearchResponse, responses=ERROR_RESPONSES)
async def search_destinations(q: SearchQuery, geoapify: GeoapifyDep) -> CitySearchResponse:
    """Search cities by name. Returns up to 5 results; an empty list if nothing matches."""
    return await search_cities(geoapify, q)
