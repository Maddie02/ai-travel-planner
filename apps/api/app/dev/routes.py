"""Developer-only tools. Registered only when ENVIRONMENT=local (see app/main.py).

Not part of the public API contract: excluded from OpenAPI so FE types are unaffected.
"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from app.api.deps import GeoapifyDep
from app.schemas.common import Interest, ResponseModel
from app.schemas.itinerary import Destination
from app.services.places import Candidate, fetch_candidates, resolve_city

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
