import asyncio
from typing import Any

import httpx
import pytest

from app.core.exceptions import AppError
from app.schemas.common import Category, Interest
from app.schemas.itinerary import Destination
from app.services.geoapify import GeoapifyClient
from app.services.places import (
    FOOD_CATEGORIES,
    MAX_ATTRACTIONS,
    MAX_FOOD_VENUES,
    fetch_candidates,
    resolve_city,
)
from tests.conftest import FakeGeoapify

CITY_ID = "51lisbon-city-id"
LISBON = Destination(
    id=CITY_ID, name="Lisbon", country="Portugal", latitude=38.7077507, longitude=-9.1365919
)


def city_details(**overrides: Any) -> dict[str, Any]:
    """Geoapify Place Details response for a city (shape verified against the live API)."""
    props: dict[str, Any] = {
        "place_id": "5144-different-id",
        "feature_type": "details",
        "name": "Lisboa",
        "city": "Lisbon",
        "country": "Portugal",
        "lat": 38.7077507,
        "lon": -9.1365919,
        "categories": ["administrative", "administrative.city_level", "populated_place.city"],
    }
    props.update(overrides)

    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": props}]}


def place(place_id: str, categories: list[str], **overrides: Any) -> dict[str, Any]:
    """One Geoapify Places feature (shape verified against the live API)."""
    props: dict[str, Any] = {
        "place_id": place_id,
        "name": f"Local name {place_id}",
        "name_international": {"en": f"Place {place_id}"},
        "categories": categories,
        "lat": 38.7,
        "lon": -9.1,
        "formatted": f"Place {place_id}, Some Street 1, Lisbon, Portugal",
        "address_line2": "Some Street 1, Lisbon, Portugal",
        "opening_hours": "Tu-Su 10:00-18:00",
        "website": "https://example.org",
    }
    props.update(overrides)

    return {"type": "Feature", "properties": props}


def places_handler(attractions: list[dict[str, Any]], food: list[dict[str, Any]]) -> Any:
    """Answer the attractions and food Places calls by their `categories` parameter."""

    def handler(request: httpx.Request) -> httpx.Response:
        is_food = request.url.params["categories"] == ",".join(FOOD_CATEGORIES)
        features = food if is_food else attractions

        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    return handler


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# --- resolve_city -----------------------------------------------------------


def test_resolve_city_returns_destination_with_requested_id(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = lambda _: httpx.Response(200, json=city_details())

    city = run(resolve_city(geoapify_client, CITY_ID))

    assert city == LISBON
    request = fake_geoapify.requests[0]
    assert request.url.path == "/v2/place-details"
    assert request.url.params["id"] == CITY_ID
    assert request.url.params["lang"] == "en"


def test_resolve_city_uses_name_when_city_field_missing(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = lambda _: httpx.Response(
        200, json=city_details(city=None, name="Porto")
    )

    assert run(resolve_city(geoapify_client, CITY_ID)).name == "Porto"


@pytest.mark.parametrize(
    "response",
    [
        # Geoapify's real answer for an unknown ID.
        httpx.Response(400, json={"statusCode": 400, "message": "Invalid Place ID"}),
        httpx.Response(200, json={"type": "FeatureCollection", "features": []}),
        httpx.Response(200, json=city_details(categories=["tourism.sights"])),  # not a city
        httpx.Response(200, json=city_details(country=None)),
        httpx.Response(200, json=city_details(lat=None)),
    ],
)
def test_resolve_city_not_found(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify, response: httpx.Response
) -> None:
    fake_geoapify.handler = lambda _: response

    with pytest.raises(AppError) as exc_info:
        run(resolve_city(geoapify_client, CITY_ID))

    assert exc_info.value.code == "city_not_found"
    assert exc_info.value.status_code == 404


def test_resolve_city_provider_failure_is_not_city_not_found(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = lambda _: httpx.Response(500)

    with pytest.raises(AppError) as exc_info:
        run(resolve_city(geoapify_client, CITY_ID))

    assert exc_info.value.code == "upstream_error"


# --- fetch_candidates: requests ---------------------------------------------


def test_one_call_per_interest_plus_food_with_expected_params(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler([place("a", ["tourism.sights"])], [])

    run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY, Interest.NATURE]))

    params = {r.url.params["categories"]: dict(r.url.params) for r in fake_geoapify.requests}

    assert set(params) == {
        "heritage,tourism.sights",
        "leisure.park,natural,beach",
        "catering.restaurant,catering.cafe",
    }
    assert params["heritage,tourism.sights"]["limit"] == str(MAX_ATTRACTIONS // 2)
    assert params["leisure.park,natural,beach"]["limit"] == str(MAX_ATTRACTIONS // 2)
    assert params["catering.restaurant,catering.cafe"]["limit"] == str(MAX_FOOD_VENUES)

    for request_params in params.values():
        assert request_params["filter"] == f"place:{CITY_ID}"
        assert request_params["bias"] == "proximity:-9.1365919,38.7077507"
        assert request_params["conditions"] == "named"
        assert request_params["lang"] == "en"

    assert all(r.url.path == "/v2/places" for r in fake_geoapify.requests)


@pytest.mark.parametrize("count", [1, 3, 5])
def test_attraction_slots_are_split_evenly_and_never_exceed_the_maximum(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify, count: int
) -> None:
    interests = [i for i in Interest if i != Interest.FOOD][:count]
    fake_geoapify.handler = places_handler([place("a", ["tourism.sights"])], [])

    run(fetch_candidates(geoapify_client, LISBON, interests))

    food = ",".join(FOOD_CATEGORIES)
    limits = [
        int(r.url.params["limit"])
        for r in fake_geoapify.requests
        if r.url.params["categories"] != food
    ]

    assert len(limits) == count
    assert len(set(limits)) == 1
    assert sum(limits) <= MAX_ATTRACTIONS


def test_food_only_makes_one_call_with_larger_limit(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler([], [place("r", ["catering.restaurant"])])

    run(fetch_candidates(geoapify_client, LISBON, [Interest.FOOD]))

    assert len(fake_geoapify.requests) == 1
    assert fake_geoapify.requests[0].url.params["limit"] == str(MAX_ATTRACTIONS)


def test_food_interest_is_fetched_once_not_as_an_attraction(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler([], [place("r", ["catering.restaurant"])])

    run(fetch_candidates(geoapify_client, LISBON, [Interest.FOOD, Interest.CULTURE]))

    categories = sorted(r.url.params["categories"] for r in fake_geoapify.requests)

    assert categories == [
        "catering.restaurant,catering.cafe",
        "entertainment.museum,entertainment.culture,tourism.attraction",
    ]


# --- fetch_candidates: normalization ----------------------------------------


def test_candidate_is_normalized_from_provider_data(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler(
        [place("m", ["building", "entertainment", "entertainment.museum"])], []
    )

    [candidate] = run(fetch_candidates(geoapify_client, LISBON, [Interest.CULTURE]))

    assert candidate.model_dump() == {
        "place_id": "m",
        "name": "Place m",  # English name preferred over the local name
        "category": Category.CULTURE,
        "is_food_venue": False,
        "latitude": 38.7,
        "longitude": -9.1,
        "address": "Some Street 1, Lisbon, Portugal",
        "opening_hours": "Tu-Su 10:00-18:00",
        "website": "https://example.org",
    }


def test_missing_optional_data_becomes_none_never_invented(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler(
        [
            place(
                "x",
                ["tourism.sights"],
                name_international=None,
                name="Only Local Name",
                address_line2=None,
                formatted=None,
                opening_hours="  ",
                website=None,
            )
        ],
        [],
    )

    [candidate] = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    assert candidate.name == "Only Local Name"
    assert candidate.address is None
    assert candidate.opening_hours is None
    assert candidate.website is None


@pytest.mark.parametrize(
    ("place_categories", "interests", "expected"),
    [
        (["heritage", "tourism.sights"], [Interest.HISTORY], Category.HISTORY),
        (["heritage.unesco"], [Interest.CULTURE, Interest.HISTORY], Category.HISTORY),
        # Matches both culture and history: the user's first interest wins.
        (["entertainment.museum", "heritage"], [Interest.HISTORY], Category.HISTORY),
        (["entertainment.museum", "heritage"], [Interest.CULTURE], Category.CULTURE),
        (["leisure.park.garden"], [Interest.NATURE], Category.NATURE),
        (["beach", "beach.beach_resort"], [Interest.NATURE], Category.NATURE),
        (["catering.bar"], [Interest.NIGHTLIFE], Category.NIGHTLIFE),
        # Matches an interest the user did not select: still categorized.
        (["commercial.marketplace"], [Interest.CULTURE], Category.SHOPPING),
        (["building", "amenity.toilet"], [Interest.CULTURE], Category.OTHER),
    ],
)
def test_category_mapping(
    geoapify_client: GeoapifyClient,
    fake_geoapify: FakeGeoapify,
    place_categories: list[str],
    interests: list[Interest],
    expected: Category,
) -> None:
    fake_geoapify.handler = places_handler([place("p", place_categories)], [])

    [candidate] = run(fetch_candidates(geoapify_client, LISBON, interests))

    assert candidate.category == expected


def test_food_venues_are_marked_and_categorized_as_food(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler(
        [place("a", ["tourism.sights"])], [place("c", ["catering", "catering.cafe"])]
    )

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))
    by_id = {c.place_id: c for c in candidates}

    assert by_id["c"].is_food_venue is True
    assert by_id["c"].category == Category.FOOD
    assert by_id["a"].is_food_venue is False


def test_invalid_and_duplicate_places_are_dropped_and_order_kept(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler(
        [
            place("1", ["tourism.sights"]),
            place("1", ["tourism.sights"]),  # duplicate
            place("no-name", ["tourism.sights"], name=None, name_international=None),
            place("no-coords", ["tourism.sights"], lat=None),
            place("", ["tourism.sights"]),  # no id
            "not a feature",
            place("2", ["tourism.sights"]),
        ],
        [place("2", ["catering.restaurant"]), place("3", ["catering.restaurant"])],
    )

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    assert [c.place_id for c in candidates] == ["1", "2", "3"]


def test_no_usable_places_returns_404(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler([place("x", ["tourism"], lat=None)], [])

    with pytest.raises(AppError) as exc_info:
        run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    assert exc_info.value.code == "no_places_found"
    assert exc_info.value.status_code == 404


def test_provider_error_propagates(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = lambda _: httpx.Response(429)

    with pytest.raises(AppError) as exc_info:
        run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    assert exc_info.value.code == "upstream_unavailable"
