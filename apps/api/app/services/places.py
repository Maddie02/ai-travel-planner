"""Candidate places for the planner (Geoapify Place Details, Places, Geocoding).

Flow: resolve the selected city -> fetch a pool per interest category -> rank by importance
(well-known landmarks first) -> keep the best per interest -> add requested places and food
venues -> deduplicate. The LLM may only choose from these candidates (#38).
"""

import asyncio
import logging
import math
from typing import Any

from fastapi import status
from pydantic import BaseModel

from app.core.exceptions import AppError
from app.schemas.common import Category, Interest
from app.schemas.itinerary import Destination
from app.services.geoapify import GeoapifyBadRequestError, GeoapifyClient
from app.services.trip_requests import PLACE_TYPE_CATEGORIES, TripRequests

logger = logging.getLogger(__name__)

PLACE_DETAILS_PATH = "/v2/place-details"
PLACES_PATH = "/v2/places"
GEOCODE_PATH = "/v1/geocode/search"

MAX_ATTRACTIONS = 40
MAX_FOOD_VENUES = 15

# Places fetched per category before ranking. Geoapify sorts by distance only, so famous
# landmarks can be far down the list (Prado: #26 of Madrid museums; Fushimi Inari: #133 of Kyoto
# heritage). Sparse categories get a deeper pool. Cost: 1 credit per 20 places returned.
DEFAULT_POOL_SIZE = 60
POOL_SIZES: dict[str, int] = {
    "entertainment.museum": 150,
    "entertainment.culture": 150,
    "heritage": 150,
}

# Geoapify is slow (10-20 s) when a category has fewer places than requested, e.g. Madrid
# heritage (4 places). Ranking pools are best effort: a slow category is skipped, not fatal.
POOL_TIMEOUT_SECONDS = 6.0

# Places added per requested place type (e.g. 3 beaches for "seaside"; the LLM picks one).
REQUESTED_TYPE_PICKS = 3

# Geocoding guards for named places: only real places, only confident matches.
# ("Prado" alone resolves to a town; "Eiffel Tower" in Madrid to a weak 0.5 match.)
NAMED_PLACE_RESULT_TYPES = ("amenity", "building")
MIN_NAMED_PLACE_CONFIDENCE = 0.8

# Two results closer than this with the same name are treated as the same place.
DUPLICATE_DISTANCE_KM = 0.15

# Interest -> Geoapify categories. All names verified against the Places API.
# A category also matches its subcategories (e.g. "heritage" matches "heritage.unesco").
INTEREST_CATEGORIES: dict[Interest, tuple[str, ...]] = {
    Interest.CULTURE: ("entertainment.museum", "entertainment.culture", "tourism.attraction"),
    Interest.HISTORY: ("heritage", "tourism.sights", "religion.place_of_worship"),
    Interest.FOOD: ("catering.restaurant", "catering.cafe"),
    Interest.NATURE: ("leisure.park", "natural", "beach"),
    Interest.SHOPPING: ("commercial.shopping_mall", "commercial.marketplace"),
    Interest.NIGHTLIFE: ("catering.bar", "catering.pub", "adult.nightclub"),
}

# Food venues are always fetched as optional lunch stops.
FOOD_CATEGORIES = INTEREST_CATEGORIES[Interest.FOOD]

# Categories that are usually minor sights (statues, plaques) unless also something more.
MINOR_SIGHT_PREFIXES = ("tourism.sights.memorial",)
MAJOR_SIGHT_PREFIXES = (
    "entertainment.museum",
    "tourism.attraction",
    "heritage",
    "building.tourism",
    "building.historic",
)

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
    requested_for: str | None = None  # The special request this place was added for.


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
    geoapify: GeoapifyClient,
    city: Destination,
    interests: list[Interest],
    requests: TripRequests | None = None,
) -> list[Candidate]:
    """Requested places first, then the best attractions per interest, then food venues.

    Each non-food interest gets an equal share of MAX_ATTRACTIONS, so a dense category (bars in
    the center) cannot crowd out another interest (parks). None usable -> 404 no_places_found.
    """
    attraction_interests = [i for i in interests if i != Interest.FOOD]

    # If food is the only interest, food venues are the main stops, so allow more of them.
    food_limit = MAX_FOOD_VENUES if attraction_interests else MAX_ATTRACTIONS

    requested_task = _fetch_requested(geoapify, city, interests, requests or TripRequests())
    interest_tasks = [
        _fetch_interest_pool(geoapify, city, interest, interests)
        for interest in attraction_interests
    ]
    food_task = _fetch_places(geoapify, city, FOOD_CATEGORIES, food_limit)

    requested, food_features, *pools = await asyncio.gather(
        requested_task, food_task, *interest_tasks
    )

    candidates: list[Candidate] = []

    for candidate in requested:
        _add_unique(candidates, candidate)

    if attraction_interests:
        per_interest = MAX_ATTRACTIONS // len(attraction_interests)

        for pool in pools:
            added = 0

            for candidate in pool:
                if added == per_interest:
                    break

                if _add_unique(candidates, candidate):
                    added += 1

    for feature in food_features:
        candidate = _to_candidate(feature, interests)

        if candidate is not None:
            _add_unique(candidates, candidate)

    if not candidates:
        raise AppError(
            f"No places found in {city.name} for the selected interests.",
            code="no_places_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    return candidates


async def _fetch_interest_pool(
    geoapify: GeoapifyClient, city: Destination, interest: Interest, interests: list[Interest]
) -> list[Candidate]:
    """All places for an interest's categories, most important first.

    Slow or unavailable categories are skipped; if every category fails, the interest cannot be
    planned honestly, so the error is raised (503, the user can retry).
    """
    categories = INTEREST_CATEGORIES[interest]
    results = await asyncio.gather(
        *(_fetch_pool_category(geoapify, city, category) for category in categories)
    )
    succeeded = [features for features in results if features is not None]

    if not succeeded:
        raise AppError(
            "The places service is temporarily unavailable. Please try again shortly.",
            code="upstream_unavailable",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    return _ranked([feature for features in succeeded for feature in features], city, interests)


async def _fetch_pool_category(
    geoapify: GeoapifyClient, city: Destination, category: str
) -> list[Any] | None:
    """One category for a ranking pool; None if it was too slow or unavailable."""
    limit = POOL_SIZES.get(category, DEFAULT_POOL_SIZE)

    try:
        return await _fetch_places(geoapify, city, (category,), limit, POOL_TIMEOUT_SECONDS)
    except AppError as exc:
        if exc.code != "upstream_unavailable":
            raise

        logger.warning("Skipped Geoapify category %s (%s)", category, exc.code)

        return None


async def _fetch_requested(
    geoapify: GeoapifyClient, city: Destination, interests: list[Interest], requests: TripRequests
) -> list[Candidate]:
    """Look up named places and fetch a few places per requested place type."""
    requests = requests.cleaned()

    named_tasks = [
        _find_named_place(geoapify, city, name, interests) for name in requests.place_names
    ]
    type_tasks = [
        _fetch_places(geoapify, city, PLACE_TYPE_CATEGORIES[place_type], DEFAULT_POOL_SIZE)
        for place_type in requests.place_types
    ]

    named = await asyncio.gather(*named_tasks)
    typed = await asyncio.gather(*type_tasks)

    found = [candidate for candidate in named if candidate is not None]

    for place_type, features in zip(requests.place_types, typed, strict=True):
        for candidate in _ranked(features, city, interests)[:REQUESTED_TYPE_PICKS]:
            found.append(candidate.model_copy(update={"requested_for": place_type.value}))

    return found


async def _find_named_place(
    geoapify: GeoapifyClient, city: Destination, name: str, interests: list[Interest]
) -> Candidate | None:
    """Geocode a place name inside the city; None if there is no confident match."""
    try:
        body = await geoapify.get(
            GEOCODE_PATH,
            {
                "text": name,
                "filter": f"place:{city.id}",
                "lang": "en",
                "format": "json",
                "limit": 1,
            },
        )
    except GeoapifyBadRequestError:
        return None

    results = body.get("results") or []
    result = results[0] if results and isinstance(results[0], dict) else None

    if result is None or result.get("result_type") not in NAMED_PLACE_RESULT_TYPES:
        return None

    rank = result.get("rank") if isinstance(result.get("rank"), dict) else {}

    if not isinstance(rank.get("confidence"), int | float):
        return None

    if rank["confidence"] < MIN_NAMED_PLACE_CONFIDENCE:
        return None

    category = result.get("category")
    props = {**result, "categories": [category] if isinstance(category, str) else []}
    candidate = _to_candidate({"properties": props}, interests)

    if candidate is None:
        return None

    return candidate.model_copy(update={"requested_for": name})


async def _fetch_places(
    geoapify: GeoapifyClient,
    city: Destination,
    categories: tuple[str, ...],
    limit: int,
    timeout: float | None = None,
) -> list[Any]:
    body = await geoapify.get(
        PLACES_PATH,
        {
            "categories": ",".join(categories),
            "filter": f"place:{city.id}",
            # Geoapify sorts by distance to this point (the city center).
            "bias": f"proximity:{city.longitude},{city.latitude}",
            "conditions": "named",
            "limit": limit,
            "lang": "en",
        },
        timeout=timeout,
    )

    return body.get("features") or []


def _ranked(features: list[Any], city: Destination, interests: list[Interest]) -> list[Candidate]:
    """Normalize, deduplicate, and sort by importance (stable: distance order breaks ties)."""
    scored: list[tuple[float, Candidate]] = []
    seen: set[str] = set()

    for feature in features:
        candidate = _to_candidate(feature, interests)

        if candidate is None or candidate.place_id in seen:
            continue

        seen.add(candidate.place_id)
        scored.append((_importance(_properties(feature) or {}, candidate, city), candidate))

    scored.sort(key=lambda item: item[0], reverse=True)

    return [candidate for _, candidate in scored]


def _importance(props: dict[str, Any], candidate: Candidate, city: Destination) -> float:
    """Higher = more worth visiting. Signals verified on Madrid, Kyoto, Lisbon, and Bari data.

    - A Wikidata link marks almost every well-known landmark (Prado, Kiyomizu-dera, ...).
    - Many name translations mean international recognition (Puerta del Sol, Plaza Mayor).
    - Memorials (statues, plaques) are usually minor.
    - Distance is a small tie-breaker, so far-away landmarks still beat central minor places.
    """
    score = 0.0
    wiki = props.get("wiki_and_media")

    if isinstance(wiki, dict) and wiki.get("wikidata"):
        score += 10

    raw = (
        (props.get("datasource") or {}).get("raw")
        if isinstance(props.get("datasource"), dict)
        else None
    )

    if isinstance(raw, dict):
        translations = sum(1 for key in raw if isinstance(key, str) and key.startswith("name:"))
        score += min(translations, 10) * 0.5

    categories = [c for c in props.get("categories") or [] if isinstance(c, str)]

    if _matches(categories, MINOR_SIGHT_PREFIXES) and not _matches(
        categories, MAJOR_SIGHT_PREFIXES
    ):
        score -= 8

    score -= 0.3 * _distance_km(
        candidate.latitude, candidate.longitude, city.latitude, city.longitude
    )

    return score


def _add_unique(candidates: list[Candidate], candidate: Candidate) -> bool:
    """Append unless it is the same place as an existing one (by ID, or same name nearby)."""
    for existing in candidates:
        same_id = existing.place_id == candidate.place_id
        same_place = existing.name.casefold() == candidate.name.casefold() and (
            _distance_km(
                existing.latitude, existing.longitude, candidate.latitude, candidate.longitude
            )
            < DUPLICATE_DISTANCE_KM
        )

        if same_id or same_place:
            return False

    candidates.append(candidate)

    return True


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2

    return 6371.0 * 2 * math.asin(math.sqrt(h))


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
