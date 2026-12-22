"""End-to-end tests of POST /api/itineraries/generate (#42).

Geoapify (place details, places, routing) is faked; the AI provider is the fake planner.
No network calls.
"""

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from app.api.deps import get_geoapify_client, get_planner
from app.core.config import Settings
from app.core.exceptions import AppError
from app.main import create_app
from app.schemas.itinerary import GenerateTripResponse
from app.services.ai.base import AIPlannerProvider, PlanningContext, PlanSelection
from app.services.ai.fake import FakePlannerProvider
from app.services.geoapify import GeoapifyClient
from app.services.places import FOOD_CATEGORIES
from app.services.planner import OPENING_HOURS_WARNING, REQUESTS_UNAVAILABLE_WARNING
from app.services.trip_requests import TripRequests
from tests.conftest import FakeGeoapify
from tests.test_itinerary_request import valid_request
from tests.test_places import city_details, place
from tests.test_routing import routing_body

GENERATE = "/api/itineraries/generate"


def geoapify_handler(routing: Any = None, hours: bool = True) -> Any:
    """City details, places per requested category, and routing (one leg per gap)."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path == "/v2/place-details":
            return httpx.Response(200, json=city_details())

        if path == "/v1/routing":
            if routing is not None:
                return routing(request)

            legs = len(request.url.params["waypoints"].split("|")) - 1

            return httpx.Response(200, json=routing_body([(600, 480)] * legs))

        category = request.url.params["categories"]
        extra = {} if hours else {"opening_hours": None}
        features = [
            place(f"{category}-{i}", category.split(","), lat=38.7 + i * 0.002, **extra)
            for i in range(6)
        ]

        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    return handler


@pytest.fixture
def app_with_fakes(
    test_settings: Settings, fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> Iterator[FastAPI]:
    fake_geoapify.handler = geoapify_handler()
    app = create_app(test_settings.model_copy(update={"ai_provider": "fake"}))
    app.dependency_overrides[get_geoapify_client] = lambda: geoapify_client
    yield app


def generate(app: FastAPI, **overrides: Any) -> httpx.Response:
    with TestClient(app) as client:
        return client.post(GENERATE, json=valid_request(**overrides))


def ok(response: httpx.Response) -> GenerateTripResponse:
    assert response.status_code == status.HTTP_200_OK, response.text

    return GenerateTripResponse.model_validate(response.json())


def candidate_ids(fake_geoapify: FakeGeoapify) -> set[str]:
    """Every place_id the fake Places API could have returned."""
    return {
        f"{r.url.params['categories']}-{i}"
        for r in fake_geoapify.requests
        if r.url.path == "/v2/places"
        for i in range(6)
    }


def use_planner(app: FastAPI, planner: AIPlannerProvider) -> None:
    app.dependency_overrides[get_planner] = lambda: planner


# --- Success ----------------------------------------------------------------------------


def test_generates_a_valid_routed_itinerary(
    app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify
) -> None:
    trip = ok(generate(app_with_fakes))

    assert trip.destination.name == "Lisbon"
    assert trip.destination.id == "example-city-id"
    assert [d.day_number for d in trip.days] == [1, 2, 3]
    assert (trip.meta.llm_provider, trip.meta.llm_model) == ("fake", "fake-planner")

    allowed = candidate_ids(fake_geoapify)

    for day in trip.days:
        assert (day.window_start, day.window_end) == ("09:00", "19:00")
        assert day.theme
        assert day.visits
        assert [v.order for v in day.visits] == list(range(1, len(day.visits) + 1))
        assert all(v.place_id in allowed for v in day.visits)
        assert all(
            day.window_start <= v.start_time < v.end_time <= day.window_end for v in day.visits
        )
        assert len(day.travel_legs) == len(day.visits) - 1
        assert all(leg.source == "routing" for leg in day.travel_legs)
        assert day.route_geometry is not None
        assert len(day.route_geometry.coordinates) == len(day.travel_legs)
        assert day.warnings == []


def test_visit_details_come_from_the_candidate(app_with_fakes: FastAPI) -> None:
    visit = ok(generate(app_with_fakes)).days[0].visits[0]

    assert visit.name == f"Place {visit.place_id}"
    assert visit.address == "Some Street 1, Lisbon, Portugal"
    assert visit.opening_hours == "Tu-Su 10:00-18:00"
    assert visit.website == "https://example.org"
    assert visit.description.startswith("Matches your interest")
    assert visit.meal is None


def test_lunch_is_a_meal_stop_at_a_food_venue(app_with_fakes: FastAPI) -> None:
    trip = ok(generate(app_with_fakes, pace="packed"))

    lunches = [v for day in trip.days for v in day.visits if v.meal == "lunch"]
    assert lunches
    assert all(v.place_id.startswith(",".join(FOOD_CATEGORIES)) for v in lunches)
    assert all("12:00" <= v.start_time < "14:30" for v in lunches)


def test_opening_hours_warning_only_when_some_visit_has_hours(
    app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify
) -> None:
    assert OPENING_HOURS_WARNING in ok(generate(app_with_fakes)).warnings

    fake_geoapify.handler = geoapify_handler(hours=False)

    trip = ok(generate(app_with_fakes))
    assert all(v.opening_hours is None for d in trip.days for v in d.visits)
    assert OPENING_HOURS_WARNING not in trip.warnings


def test_different_interests_and_pace_give_different_plans(app_with_fakes: FastAPI) -> None:
    def plan(**overrides: Any) -> list[list[str]]:
        trip = ok(generate(app_with_fakes, **overrides))

        return [[v.place_id for v in d.visits if v.meal is None] for d in trip.days]

    culture = plan(interests=["culture"], pace="balanced")
    nature = plan(interests=["nature"], pace="balanced")
    relaxed = plan(interests=["culture"], pace="relaxed")

    assert culture != nature
    assert {len(day) for day in relaxed} != {len(day) for day in culture}


def test_arrival_and_departure_windows_are_used(app_with_fakes: FastAPI) -> None:
    trip = ok(generate(app_with_fakes, arrival_time="13:10", departure_time="16:00"))

    windows = [(d.window_start, d.window_end) for d in trip.days]
    assert windows == [("14:15", "19:00"), ("09:00", "19:00"), ("09:00", "14:30")]


# --- Partial problems -> 200 with warnings ------------------------------------------------


def test_routing_failure_still_returns_the_trip_with_estimates(
    app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify
) -> None:
    fake_geoapify.handler = geoapify_handler(routing=lambda _: httpx.Response(503))

    trip = ok(generate(app_with_fakes))

    for day in trip.days:
        assert day.visits
        assert day.route_geometry is None
        assert all(leg.source == "straight_line" for leg in day.travel_legs)
        assert any("routing was unavailable" in w for w in day.warnings)


def test_day_without_time_is_empty_with_warning(app_with_fakes: FastAPI) -> None:
    trip = ok(generate(app_with_fakes, arrival_time="18:30"))

    first = trip.days[0]
    assert first.visits == []
    assert first.travel_legs == []
    assert first.route_geometry is None
    assert "after arrival" in first.warnings[0]
    assert all(day.visits for day in trip.days[1:])


def test_trip_without_any_time_skips_candidates_and_llm(
    app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify
) -> None:
    class NoCalls(FakePlannerProvider):
        async def select_places(self, context: PlanningContext) -> PlanSelection:
            raise AssertionError("The LLM must not be called.")

    use_planner(app_with_fakes, NoCalls())
    start = valid_request()["start_date"]

    trip = ok(generate(app_with_fakes, end_date=start, arrival_time="18:30"))

    (day,) = trip.days
    assert day.visits == []
    assert "after arrival" in day.warnings[0]
    assert trip.warnings == []
    assert [r.url.path for r in fake_geoapify.requests] == ["/v2/place-details"]


def test_failed_request_extraction_continues_with_a_warning(app_with_fakes: FastAPI) -> None:
    class BusyExtraction(FakePlannerProvider):
        async def extract_requests(self, special_requests: str, city_name: str) -> TripRequests:
            raise AppError("Busy.", code="upstream_unavailable", status_code=503)

    use_planner(app_with_fakes, BusyExtraction())

    trip = ok(generate(app_with_fakes, special_requests="I'd love to see the Prado"))

    assert REQUESTS_UNAVAILABLE_WARNING in trip.warnings
    assert all(day.visits for day in trip.days)


# --- Errors --------------------------------------------------------------------------------


def error(response: httpx.Response, status_code: int, code: str) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["code"] == code
    assert body["message"]
    assert set(body) <= {"code", "message", "details"}  # `details` is omitted when empty.

    return body


def test_unknown_city_is_404(app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify) -> None:
    fake_geoapify.handler = lambda _: httpx.Response(400, json={"message": "Invalid Place ID"})

    error(generate(app_with_fakes), 404, "city_not_found")


def test_no_places_is_404(app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/place-details":
            return httpx.Response(200, json=city_details())

        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    fake_geoapify.handler = handler

    error(generate(app_with_fakes), 404, "no_places_found")


def test_llm_without_valid_stops_twice_is_502(app_with_fakes: FastAPI) -> None:
    class Useless(FakePlannerProvider):
        calls = 0

        async def select_places(self, context: PlanningContext) -> PlanSelection:
            Useless.calls += 1

            return PlanSelection(days=[])

    use_planner(app_with_fakes, Useless())

    error(generate(app_with_fakes), 502, "llm_invalid_output")
    assert Useless.calls == 2


def test_llm_unavailable_is_503(app_with_fakes: FastAPI) -> None:
    class Busy(FakePlannerProvider):
        async def select_places(self, context: PlanningContext) -> PlanSelection:
            raise AppError("Busy.", code="upstream_unavailable", status_code=503)

    use_planner(app_with_fakes, Busy())

    error(generate(app_with_fakes), 503, "upstream_unavailable")


def test_missing_geoapify_key_is_configuration_error(test_settings: Settings) -> None:
    app = create_app(test_settings.model_copy(update={"ai_provider": "fake"}))

    error(generate(app), 500, "configuration_error")


def test_invalid_input_never_calls_providers(
    app_with_fakes: FastAPI, fake_geoapify: FakeGeoapify
) -> None:
    error(generate(app_with_fakes, interests=[]), 422, "validation_error")
    assert fake_geoapify.requests == []
