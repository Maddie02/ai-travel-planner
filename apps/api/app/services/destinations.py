from typing import Any

from app.schemas.destinations import CitySearchResponse, CitySearchResult
from app.services.geoapify import GeoapifyClient

MAX_RESULTS = 5
AUTOCOMPLETE_PATH = "/v1/geocode/autocomplete"


async def search_cities(geoapify: GeoapifyClient, query: str) -> CitySearchResponse:
    """Search cities by name using Geoapify Address Autocomplete (`type=city`)."""
    body = await geoapify.get(
        AUTOCOMPLETE_PATH,
        {
            "text": query.strip(),
            "type": "city",
            "limit": MAX_RESULTS,
            "lang": "en",
            "format": "json",
        },
    )

    results: list[CitySearchResult] = []
    seen: set[str] = set()

    for item in body.get("results") or []:
        city = _to_city(item)

        if city is None or city.id in seen:
            continue

        seen.add(city.id)
        results.append(city)

        if len(results) == MAX_RESULTS:
            break

    return CitySearchResponse(results=results)


def _to_city(item: Any) -> CitySearchResult | None:
    """Map one Geoapify result to a city, or None if it is not a usable city."""
    if not isinstance(item, dict) or item.get("result_type") != "city":
        return None

    place_id = item.get("place_id")
    name = item.get("city") or item.get("name")
    country = item.get("country")
    lat, lon = item.get("lat"), item.get("lon")

    if not (place_id and name and country) or lat is None or lon is None:
        return None

    try:
        return CitySearchResult(
            id=str(place_id),
            name=str(name),
            region=item.get("state") or item.get("county"),
            country=str(country),
            latitude=float(lat),
            longitude=float(lon),
        )
    except (TypeError, ValueError):
        return None
