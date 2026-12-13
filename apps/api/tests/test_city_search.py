import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_GEOAPIFY_KEY, FakeGeoapify

SEARCH_URL = "/api/destinations/search"


def geo_city(**overrides: Any) -> dict[str, Any]:
    """A Geoapify autocomplete result (format=json) for a city."""
    item: dict[str, Any] = {
        "place_id": "51lisbon",
        "result_type": "city",
        "name": "Lisbon",
        "city": "Lisbon",
        "state": "Lisbon",
        "country": "Portugal",
        "country_code": "pt",
        "lat": 38.7077507,
        "lon": -9.1365919,
        "formatted": "Lisbon, Portugal",
    }
    item.update(overrides)
    return item


def respond_with(*items: dict[str, Any]) -> Any:
    return lambda _: httpx.Response(200, json={"results": list(items)})


def test_search_returns_mapped_cities(client: TestClient, geoapify: FakeGeoapify) -> None:
    geoapify.handler = respond_with(
        geo_city(),
        geo_city(
            place_id="51lisse",
            name="Lisse",
            city="Lisse",
            state="South Holland",
            country="Netherlands",
            lat=52.25,
            lon=4.55,
        ),
    )

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert response.status_code == 200
    assert response.json() == {
        "results": [
            {
                "id": "51lisbon",
                "name": "Lisbon",
                "region": "Lisbon",
                "country": "Portugal",
                "latitude": 38.7077507,
                "longitude": -9.1365919,
            },
            {
                "id": "51lisse",
                "name": "Lisse",
                "region": "South Holland",
                "country": "Netherlands",
                "latitude": 52.25,
                "longitude": 4.55,
            },
        ]
    }


def test_search_sends_expected_query_to_geoapify(
    client: TestClient, geoapify: FakeGeoapify
) -> None:
    client.get(SEARCH_URL, params={"q": "  Lisb  "})

    request = geoapify.requests[0]
    assert request.url.path == "/v1/geocode/autocomplete"
    assert dict(request.url.params) == {
        "text": "Lisb",
        "type": "city",
        "limit": "5",
        "lang": "en",
        "format": "json",
        "apiKey": TEST_GEOAPIFY_KEY,
    }


def test_no_results_returns_empty_list(client: TestClient, geoapify: FakeGeoapify) -> None:
    response = client.get(SEARCH_URL, params={"q": "Atlantiz"})

    assert response.status_code == 200
    assert response.json() == {"results": []}


def test_non_city_incomplete_and_duplicate_results_are_skipped(
    client: TestClient, geoapify: FakeGeoapify
) -> None:
    geoapify.handler = respond_with(
        geo_city(),
        geo_city(),  # duplicate place_id
        geo_city(place_id="51street", result_type="street"),
        geo_city(place_id="51nocountry", country=None),
        geo_city(place_id="51nocoords", lat=None),
        geo_city(place_id=None, name="No Id"),
    )

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert [city["id"] for city in response.json()["results"]] == ["51lisbon"]


def test_region_falls_back_to_county_then_null(client: TestClient, geoapify: FakeGeoapify) -> None:
    geoapify.handler = respond_with(
        geo_city(place_id="a", state=None, county="Some County"),
        geo_city(place_id="b", state=None),
    )

    results = client.get(SEARCH_URL, params={"q": "Lis"}).json()["results"]

    assert [city["region"] for city in results] == ["Some County", None]


def test_at_most_five_results(client: TestClient, geoapify: FakeGeoapify) -> None:
    geoapify.handler = respond_with(*(geo_city(place_id=f"id{i}") for i in range(8)))

    results = client.get(SEARCH_URL, params={"q": "Lis"}).json()["results"]

    assert len(results) == 5


@pytest.mark.parametrize("q", ["L", "  L  ", "   "])
def test_query_shorter_than_two_characters_returns_422(
    client: TestClient, geoapify: FakeGeoapify, q: str
) -> None:
    response = client.get(SEARCH_URL, params={"q": q})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert geoapify.requests == []


def test_missing_query_returns_422(client: TestClient, geoapify: FakeGeoapify) -> None:
    assert client.get(SEARCH_URL).status_code == 422


# --- Provider errors --------------------------------------------------------


def raise_error(exc_type: type[httpx.HTTPError]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type("provider failed", request=request)

    return handler


@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout, httpx.ConnectError])
def test_timeout_or_network_error_returns_503(
    client: TestClient, geoapify: FakeGeoapify, exc_type: type[httpx.HTTPError]
) -> None:
    geoapify.handler = raise_error(exc_type)

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert response.status_code == 503
    assert response.json()["code"] == "upstream_unavailable"


def test_rate_limit_returns_503(client: TestClient, geoapify: FakeGeoapify) -> None:
    geoapify.handler = lambda _: httpx.Response(429, json={"message": "Too many requests"})

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert response.status_code == 503
    assert response.json()["code"] == "upstream_unavailable"


@pytest.mark.parametrize("status_code", [401, 403])
def test_rejected_key_returns_configuration_error(
    client: TestClient, geoapify: FakeGeoapify, status_code: int
) -> None:
    geoapify.handler = lambda _: httpx.Response(status_code, json={"message": "Invalid apiKey"})

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert response.status_code == 500
    assert response.json()["code"] == "configuration_error"
    assert "GEOAPIFY_API_KEY" in response.json()["message"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"message": "Internal error"}),
        httpx.Response(400, json={"message": "Bad request"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=["not", "an", "object"]),
    ],
)
def test_other_provider_errors_return_502(
    client: TestClient, geoapify: FakeGeoapify, response: httpx.Response
) -> None:
    geoapify.handler = lambda _: response

    result = client.get(SEARCH_URL, params={"q": "Lis"})

    assert result.status_code == 502
    assert result.json()["code"] == "upstream_error"


def test_missing_key_returns_configuration_error(client: TestClient) -> None:
    # No `geoapify` fixture: the real client is used with settings that have no key,
    # so the request fails before any network call.
    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert response.status_code == 500
    assert response.json()["code"] == "configuration_error"
    assert "GEOAPIFY_API_KEY" in response.json()["message"]


# --- Secrets ----------------------------------------------------------------


@pytest.mark.parametrize(
    "handler",
    [
        respond_with(geo_city()),
        raise_error(httpx.ReadTimeout),
        raise_error(httpx.ConnectError),
        lambda _: httpx.Response(401),
        lambda _: httpx.Response(500),
    ],
)
def test_api_key_never_in_response_or_logs(
    client: TestClient,
    geoapify: FakeGeoapify,
    caplog: pytest.LogCaptureFixture,
    handler: Any,
) -> None:
    geoapify.handler = handler
    caplog.set_level(logging.DEBUG)

    response = client.get(SEARCH_URL, params={"q": "Lis"})

    assert TEST_GEOAPIFY_KEY not in response.text
    assert TEST_GEOAPIFY_KEY not in caplog.text
