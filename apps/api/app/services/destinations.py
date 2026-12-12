from app.schemas.destinations import CitySearchResponse
from app.schemas.examples import CITY_SEARCH_RESPONSE_EXAMPLE


def search_cities(query: str) -> CitySearchResponse:
    """STUB (#35): returns the static contract example. Real Geoapify search comes in #36.

    Returns the example city only if its name contains the query, so the frontend can also
    exercise the "no results" state.
    """
    example = CitySearchResponse.model_validate(CITY_SEARCH_RESPONSE_EXAMPLE)
    needle = query.strip().casefold()
    return CitySearchResponse(
        results=[city for city in example.results if needle in city.name.casefold()]
    )
