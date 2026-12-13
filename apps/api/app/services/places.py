"""Candidate places for the planner (Geoapify Place Details + Places).

Flow: resolve the selected city -> fetch attractions for the selected interests and food
venues -> normalize -> deduplicate. The LLM may only choose from these candidates (#38).
"""

import asyncio
from typing import Any

from fastapi import status
from pydantic import BaseModel

from app.core.exceptions import AppError
from app.schemas.common import Category, Interest
from app.schemas.itinerary import Destination
from app.services.geoapify import GeoapifyBadRequestError, GeoapifyClient

PLACE_DETAILS_PATH = "/v2/place-details"
PLACES_PATH = "/v2/places"

MAX_ATTRACTIONS = 40
MAX_FOOD_VENUES = 15

# Interest -> Geoapify categories. All names verified against the Places API.
# A category also matches its subcategories (e.g. "heritage" matches "heritage.unesco").
INTEREST_CATEGORIES: dict[Interest, tuple[str, ...]] = {
    Interest.CULTURE: ("entertainment.museum", "entertainment.culture", "tourism.attraction"),
    Interest.HISTORY: ("heritage", "tourism.sights"),
    Interest.FOOD: ("catering.restaurant", "catering.cafe"),
    Interest.NATURE: ("leisure.park", "natural", "beach"),
    Interest.SHOPPING: ("commercial.shopping_mall", "commercial.marketplace"),
    Interest.NIGHTLIFE: ("catering.bar", "catering.pub", "adult.nightclub"),
}

# Food venues are always fetched as optional lunch stops.
FOOD_CATEGORIES = INTEREST_CATEGORIES[Interest.FOOD]

# Geoapify categories that identify a city/town (Place Details for a city_id).
CITY_CATEGORY_PREFIXES = ("populated_place", "administrative")


class Candidate(BaseModel):
    """A real place the LLM may choose from. Values come from Geoapify, never from the LLM."""

    place_id: str
    name: str
    category: Category
    is_food_venue: bool
    latitude: float
    longitude: float
    address: str | None
    opening_hours: str | None
    website: str | None


async def resolve_city(geoapify: GeoapifyClient, city_id: str) -> Destination:
    """Look up the selected city. Unknown or non-city IDs -> 404 city_not_found."""
    try:
        body = await geoapify.get(PLACE_DETAILS_PATH, {"id": city_id, "lang": "en"})
    except GeoapifyBadRequestError:
        # Geoapify answers 400 "Invalid Place ID" for unknown IDs.
        raise _city_not_found() from None

    features = body.get("features") or []
    props = _properties(features[0]) if features else None

    if props is None or not _is_city(props):
        raise _city_not_found()

    name = props.get("city") or props.get("name")
    country = props.get("country")
    lat, lon = props.get("lat"), props.get("lon")

    if not (name and country) or lat is None or lon is None:
        raise _city_not_found()

    # Keep the ID the client sent: Geoapify may return a different place_id for the same city.
    return Destination(
        id=city_id,
        name=str(name),
        country=str(country),
        latitude=float(lat),
        longitude=float(lon),
    )


async def fetch_candidates(
    geoapify: GeoapifyClient, city: Destination, interests: list[Interest]
) -> list[Candidate]:
    """Fetch attractions for the interests plus food venues. None usable -> 404.

    One Places call per non-food interest, each with an equal share of MAX_ATTRACTIONS, so a
    dense category (e.g. bars in the center) cannot crowd out another interest (e.g. parks).
    """
    attraction_interests = [i for i in interests if i != Interest.FOOD]

    # If food is the only interest, food venues are the main stops, so allow more of them.
    food_limit = MAX_FOOD_VENUES if attraction_interests else MAX_ATTRACTIONS

    requests = []

    if attraction_interests:
        per_interest = MAX_ATTRACTIONS // len(attraction_interests)

        for interest in attraction_interests:
            categories = INTEREST_CATEGORIES[interest]
            requests.append(_fetch_places(geoapify, city, categories, per_interest))

    requests.append(_fetch_places(geoapify, city, FOOD_CATEGORIES, food_limit))

    results = await asyncio.gather(*requests)

    candidates: list[Candidate] = []
    seen: set[str] = set()

    for features in results:
        for feature in features:
            candidate = _to_candidate(feature, interests)

            if candidate is None or candidate.place_id in seen:
                continue

            seen.add(candidate.place_id)
            candidates.append(candidate)

    if not candidates:
        raise AppError(
            f"No places found in {city.name} for the selected interests.",
            code="no_places_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    return candidates


async def _fetch_places(
    geoapify: GeoapifyClient, city: Destination, categories: tuple[str, ...], limit: int
) -> list[Any]:
    body = await geoapify.get(
        PLACES_PATH,
        {
            "categories": ",".join(categories),
            "filter": f"place:{city.id}",
            # Prefer central places; Geoapify sorts by distance to this point.
            "bias": f"proximity:{city.longitude},{city.latitude}",
            "conditions": "named",
            "limit": limit,
            "lang": "en",
        },
    )

    return body.get("features") or []


def _to_candidate(feature: Any, interests: list[Interest]) -> Candidate | None:
    """Normalize one Geoapify feature, or None if it has no name, ID, or coordinates."""
    props = _properties(feature)

    if props is None:
        return None

    place_id = props.get("place_id")
    name = _english_name(props)
    lat, lon = props.get("lat"), props.get("lon")

    if not (place_id and name) or lat is None or lon is None:
        return None

    place_categories = [c for c in props.get("categories") or [] if isinstance(c, str)]

    try:
        return Candidate(
            place_id=str(place_id),
            name=name,
            category=_category_for(place_categories, interests),
            is_food_venue=_matches(place_categories, FOOD_CATEGORIES),
            latitude=float(lat),
            longitude=float(lon),
            address=_text(props.get("address_line2") or props.get("formatted")),
            opening_hours=_text(props.get("opening_hours")),
            website=_text(props.get("website")),
        )
    except (TypeError, ValueError):
        return None


def _category_for(place_categories: list[str], interests: list[Interest]) -> Category:
    """The first matching interest, checking the user's interests first; otherwise `other`."""
    ordered = [*interests, *(i for i in Interest if i not in interests)]

    for interest in ordered:
        if _matches(place_categories, INTEREST_CATEGORIES[interest]):
            return Category(interest.value)

    return Category.OTHER


def _matches(place_categories: list[str], wanted: tuple[str, ...]) -> bool:
    return any(c == w or c.startswith(f"{w}.") for c in place_categories for w in wanted)


def _english_name(props: dict[str, Any]) -> str | None:
    international = props.get("name_international")
    english = international.get("en") if isinstance(international, dict) else None

    return _text(english) or _text(props.get("name"))


def _is_city(props: dict[str, Any]) -> bool:
    categories = [c for c in props.get("categories") or [] if isinstance(c, str)]

    return _matches(categories, CITY_CATEGORY_PREFIXES)


def _properties(feature: Any) -> dict[str, Any] | None:
    if not isinstance(feature, dict):
        return None

    props = feature.get("properties")

    return props if isinstance(props, dict) else None


def _text(value: Any) -> str | None:
    """Non-empty stripped string, else None (never invent a value)."""
    if not isinstance(value, str):
        return None

    return value.strip() or None


def _city_not_found() -> AppError:
    return AppError(
        "The selected city could not be found.",
        code="city_not_found",
        status_code=status.HTTP_404_NOT_FOUND,
    )
