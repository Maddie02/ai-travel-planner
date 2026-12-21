import httpx
from fastapi.testclient import TestClient

from app.api.deps import get_geoapify_client
from app.core.config import Settings
from app.main import create_app
from app.services.geoapify import GeoapifyClient
from tests.conftest import FakeGeoapify
from tests.test_places import city_details, place
from tests.test_routing import routing_body


def places_and_city_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v2/place-details":
        return httpx.Response(200, json=city_details())

    if request.url.path == "/v1/routing":
        legs = len(request.url.params["waypoints"].split("|")) - 1

        return httpx.Response(200, json=routing_body([(500, 600)] * legs))

    features = [
        place(f"{request.url.params['categories']}-{i}", ["tourism.sights"]) for i in range(4)
    ]

    return httpx.Response(200, json={"type": "FeatureCollection", "features": features})


def test_dev_routes_available_locally(client: TestClient) -> None:
    assert client.get("/dev/places").status_code == 200


def test_dev_routes_disabled_outside_local() -> None:
    settings = Settings(_env_file=None, environment="production")

    with TestClient(create_app(settings)) as client:
        assert client.get("/dev/places").status_code == 404
        assert client.get("/dev/candidates", params={"city_id": "x"}).status_code == 404


def test_dev_routes_not_in_openapi(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert not any(path.startswith("/dev") for path in paths)


def test_dev_plan_runs_candidates_and_fake_planner(
    test_settings: Settings, fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = places_and_city_handler
    app = create_app(test_settings.model_copy(update={"ai_provider": "fake"}))
    app.dependency_overrides[get_geoapify_client] = lambda: geoapify_client

    with TestClient(app) as client:
        response = client.post(
            "/dev/plan",
            json={"city_id": "city-1", "days": 2, "interests": ["history"], "pace": "relaxed"},
        )

    assert response.status_code == 200
    body = response.json()
    assert (body["provider"], body["model"]) == ("fake", "fake-planner")
    assert [d["day_number"] for d in body["days"]] == [1, 2]
    assert body["days"][0]["target"] == "2-3"
    assert body["days"][0]["window"] == "09:00-19:00"
    timeline = [stop for day in body["days"] for stop in day["timeline"]]
    assert timeline
    assert all(stop["name"] and stop["start"] < stop["end"] for stop in timeline)
    legs = [stop["travel_before"] for stop in timeline if stop["travel_before"]]
    assert legs
    assert all("(route)" in leg for leg in legs)
    assert all(day["routed"] for day in body["days"] if len(day["timeline"]) > 1)


def test_dev_plan_uses_arrival_window(
    test_settings: Settings, fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = places_and_city_handler
    app = create_app(test_settings.model_copy(update={"ai_provider": "fake"}))
    app.dependency_overrides[get_geoapify_client] = lambda: geoapify_client

    with TestClient(app) as client:
        response = client.post(
            "/dev/plan",
            json={
                "city_id": "city-1",
                "days": 2,
                "interests": ["history"],
                "pace": "balanced",
                "arrival_time": "18:30",
            },
        )

    assert response.status_code == 200
    first = response.json()["days"][0]
    assert first["window"] == "19:00-19:00"
    assert first["timeline"] == []
    assert "after arrival" in first["warnings"][0]


def test_dev_plan_invalid_travelers_returns_422(client: TestClient) -> None:
    response = client.post(
        "/dev/plan",
        json={
            "city_id": "city-1",
            "days": 2,
            "interests": ["culture"],
            "pace": "balanced",
            "traveler_type": "couple",
            "adult_count": 3,
        },
    )

    assert response.status_code == 422
    assert response.json()["details"][0]["loc"][-1] == "adult_count"
