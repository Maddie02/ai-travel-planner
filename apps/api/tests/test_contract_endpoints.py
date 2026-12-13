from fastapi.testclient import TestClient

from app.schemas.examples import GENERATE_RESPONSE_EXAMPLE
from tests.test_itinerary_request import days_from_now, valid_request


def test_generate_returns_contract_example(client: TestClient) -> None:
    response = client.post("/api/itineraries/generate", json=valid_request())

    assert response.status_code == 200
    assert response.json() == GENERATE_RESPONSE_EXAMPLE


def test_generate_invalid_input_returns_field_level_422(client: TestClient) -> None:
    data = valid_request(
        start_date=days_from_now(10),
        end_date=days_from_now(20),
        traveler_type="solo",
        adult_count=2,
        interests=[],
        special_requests="secret text that must not be echoed",
    )

    response = client.post("/api/itineraries/generate", json=data)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["message"] == "Request validation failed."
    fields = {tuple(error["loc"]) for error in body["details"]}
    assert fields == {("body", "end_date"), ("body", "adult_count"), ("body", "interests")}
    for error in body["details"]:
        assert set(error) == {"loc", "msg", "type"}
        assert not error["msg"].startswith("Value error")
    assert "secret text" not in response.text


def test_openapi_documents_contract(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    assert "/api/destinations/search" in spec["paths"]
    generate = spec["paths"]["/api/itineraries/generate"]["post"]
    assert generate["responses"]["422"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }
    schemas = spec["components"]["schemas"]
    for name in ("GenerateTripRequest", "GenerateTripResponse", "CitySearchResponse"):
        assert name in schemas
    assert "HTTPValidationError" not in schemas
