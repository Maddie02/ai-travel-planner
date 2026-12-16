import asyncio
from typing import Any

import httpx
import pytest

from app.core.exceptions import AppError
from app.schemas.common import Category, Interest
from app.schemas.itinerary import Destination
from app.services.geoapify import GeoapifyClient
from app.services.places import (
    DEFAULT_POOL_SIZE,
    FOOD_CATEGORIES,
    INTEREST_CATEGORIES,
    MAX_ATTRACTIONS,
    MAX_FOOD_VENUES,
    POOL_SIZES,
    fetch_candidates,
    resolve_city,
)
from app.services.trip_requests import PlaceType, TripRequests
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


def test_one_call_per_category_plus_food_with_expected_params(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = places_handler([place("a", ["tourism.sights"])], [])

    run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY, Interest.NATURE]))

    params = {r.url.params["categories"]: dict(r.url.params) for r in fake_geoapify.requests}

    assert set(params) == {
        "heritage",
        "tourism.sights",
        "religion.place_of_worship",
        "leisure.park",
        "natural",
        "beach",
        "catering.restaurant,catering.cafe",
    }
    assert params["heritage"]["limit"] == str(POOL_SIZES["heritage"])
    assert params["tourism.sights"]["limit"] == str(DEFAULT_POOL_SIZE)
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

    def handler(request: httpx.Request) -> httpx.Response:
        category = request.url.params["categories"]
        is_food = category == ",".join(FOOD_CATEGORIES)
        features = [] if is_food else [place(f"{category}-{i}", [category]) for i in range(60)]

        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    fake_geoapify.handler = handler

    candidates = run(fetch_candidates(geoapify_client, LISBON, interests))
    attractions = [c for c in candidates if not c.is_food_venue]

    assert len(attractions) == (MAX_ATTRACTIONS // count) * count
    assert len(attractions) <= MAX_ATTRACTIONS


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
        "entertainment.culture",
        "entertainment.museum",
        "tourism.attraction",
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
        "requested_for": None,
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


# --- ranking (#61) ------------------------------------------------------------


def ranked_names(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify, features: list[dict[str, Any]]
) -> list[str]:
    fake_geoapify.handler = places_handler(features, [])
    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    return [c.name for c in candidates if not c.is_food_venue]


def test_wikidata_landmark_ranks_before_closer_minor_places(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    features = [
        place("near", ["tourism.sights"], name_international={"en": "Near"}),
        place(
            "far",
            ["tourism.sights"],
            name_international={"en": "Landmark"},
            lat=38.75,  # ~5 km from the center
            wiki_and_media={"wikidata": "Q1"},
        ),
    ]

    assert ranked_names(geoapify_client, fake_geoapify, features)[0] == "Landmark"


def test_name_translations_raise_rank(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    raw = {"name": "x", "name:en": "x", "name:de": "x", "name:fr": "x", "name:es": "x"}
    features = [
        place("plain", ["tourism.sights"], name_international={"en": "Plain"}),
        place(
            "famous",
            ["tourism.sights"],
            name_international={"en": "Famous"},
            datasource={"raw": raw},
        ),
    ]

    assert ranked_names(geoapify_client, fake_geoapify, features)[0] == "Famous"


def test_memorials_rank_below_other_sights(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    features = [
        place(
            "statue",
            ["tourism.sights", "tourism.sights.memorial"],
            name_international={"en": "Statue"},
            wiki_and_media={"wikidata": "Q2"},
        ),
        place(
            "museum",
            ["entertainment.museum", "tourism.sights.memorial"],
            name_international={"en": "Memorial Museum"},
            wiki_and_media={"wikidata": "Q3"},
        ),
        place(
            "square",
            ["tourism.sights.square"],
            name_international={"en": "Square"},
            wiki_and_media={"wikidata": "Q4"},
        ),
    ]

    names = ranked_names(geoapify_client, fake_geoapify, features)

    assert names.index("Memorial Museum") < names.index("Statue")
    assert names.index("Square") < names.index("Statue")


def test_slow_category_is_skipped_not_fatal(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["categories"] == "heritage":
            raise httpx.ReadTimeout("slow", request=request)

        return places_handler([place("a", ["tourism.sights"])], [])(request)

    fake_geoapify.handler = handler

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY]))

    assert [c.place_id for c in candidates] == ["a"]


def test_all_categories_of_an_interest_failing_is_unavailable(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["categories"] in INTEREST_CATEGORIES[Interest.HISTORY]:
            raise httpx.ReadTimeout("slow", request=request)

        return places_handler([place("a", ["tourism.sights"])], [])(request)

    fake_geoapify.handler = handler

    with pytest.raises(AppError) as exc_info:
        run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY, Interest.NATURE]))

    assert exc_info.value.code == "upstream_unavailable"


# --- requested places (#61) -----------------------------------------------------


def geocode_result(**overrides: Any) -> dict[str, Any]:
    """Geoapify geocode search result (format=json; shape verified against the live API)."""
    result: dict[str, Any] = {
        "place_id": "geo-prado",
        "name": "Prado Museum",
        "result_type": "amenity",
        "category": "entertainment.museum",
        "lat": 40.4138,
        "lon": -3.6921,
        "address_line2": "Calle de Ruiz de Alarcón 23, Madrid",
        "rank": {"confidence": 1, "match_type": "full_match"},
    }
    result.update(overrides)

    return result


def requests_handler(
    geocode: dict[str, Any] | None, beaches: list[dict[str, Any]] | None = None
) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/geocode/search":
            return httpx.Response(200, json={"results": [geocode] if geocode else []})

        if request.url.params["categories"] == "beach":
            return httpx.Response(200, json={"features": beaches or []})

        return places_handler([place("a", ["tourism.sights"])], [])(request)

    return handler


def test_named_place_is_looked_up_in_the_city_and_listed_first(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = requests_handler(geocode_result())
    requests = TripRequests(place_names=["Prado Museum"])

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY], requests))

    assert candidates[0].name == "Prado Museum"
    assert candidates[0].requested_for == "Prado Museum"
    assert candidates[0].category == Category.CULTURE

    geocode = next(r for r in fake_geoapify.requests if r.url.path == "/v1/geocode/search")

    assert geocode.url.params["text"] == "Prado Museum"
    assert geocode.url.params["filter"] == f"place:{CITY_ID}"


@pytest.mark.parametrize(
    "result",
    [
        None,
        geocode_result(result_type="city", name="Prado"),  # "Prado" alone is a town
        geocode_result(rank={"confidence": 0.5}),  # weak match ("Eiffel Tower" in Madrid)
        geocode_result(rank={}),
    ],
)
def test_unconfident_named_places_are_ignored(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify, result: dict[str, Any] | None
) -> None:
    fake_geoapify.handler = requests_handler(result)
    requests = TripRequests(place_names=["Prado"])

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY], requests))

    assert all(c.requested_for is None for c in candidates)


def test_requested_place_also_in_pool_appears_once_as_requested(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = requests_handler(
        geocode_result(place_id="a", name="Place a", lat=38.7, lon=-9.1)
    )
    requests = TripRequests(place_names=["Place a"])

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY], requests))
    matches = [c for c in candidates if c.place_id == "a"]

    assert len(matches) == 1
    assert matches[0].requested_for == "Place a"


def test_requested_place_type_adds_top_places_of_that_type(
    geoapify_client: GeoapifyClient, fake_geoapify: FakeGeoapify
) -> None:
    beaches = [place(f"b{i}", ["beach"], name_international={"en": f"Beach {i}"}) for i in range(5)]
    fake_geoapify.handler = requests_handler(None, beaches)
    requests = TripRequests(place_types=[PlaceType.BEACH])

    candidates = run(fetch_candidates(geoapify_client, LISBON, [Interest.HISTORY], requests))
    requested = [c for c in candidates if c.requested_for == "beach"]

    assert [c.name for c in requested] == ["Beach 0", "Beach 1", "Beach 2"]
    assert candidates[:3] == requested
