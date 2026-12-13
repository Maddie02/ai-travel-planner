from datetime import date, timedelta
from typing import Any

import pytest

from app.schemas.common import Category, Pace
from app.schemas.itinerary import Destination, GenerateTripRequest
from app.services.ai.base import PlanningContext
from app.services.ai.context import (
    FULL_DAY_MINUTES,
    alias_candidates,
    build_planning_context,
    pace_target,
)
from app.services.places import Candidate
from tests.test_itinerary_request import valid_request

CITY = Destination(id="c1", name="Lisbon", country="Portugal", latitude=38.7, longitude=-9.1)


def candidate(place_id: str, **overrides: Any) -> Candidate:
    data: dict[str, Any] = {
        "place_id": place_id,
        "name": f"Place {place_id[-1]}",
        "category": Category.CULTURE,
        "is_food_venue": False,
        "latitude": 38.71,
        "longitude": -9.13,
        "address": None,
        "opening_hours": None,
        "website": None,
    }
    data.update(overrides)

    return Candidate(**data)


def planning_context(**request_overrides: Any) -> PlanningContext:
    request = GenerateTripRequest.model_validate(valid_request(**request_overrides))
    start = request.start_date
    days = [(start + timedelta(days=i), FULL_DAY_MINUTES) for i in range(request.trip_days)]
    candidates = [
        candidate("geoapify-place-id-1"),
        candidate("geoapify-place-id-2", category=Category.HISTORY),
        candidate("geoapify-place-id-3", category=Category.FOOD, is_food_venue=True),
    ]

    return build_planning_context(request, CITY, candidates, days)


@pytest.mark.parametrize(
    ("pace", "expected"),
    [(Pace.RELAXED, (2, 3)), (Pace.BALANCED, (3, 4)), (Pace.PACKED, (4, 5))],
)
def test_full_day_pace_targets(pace: Pace, expected: tuple[int, int]) -> None:
    assert pace_target(pace, FULL_DAY_MINUTES) == expected
    assert pace_target(pace, FULL_DAY_MINUTES + 60) == expected


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [(300, (2, 2)), (150, (1, 1)), (60, (0, 0)), (0, (0, 0)), (-10, (0, 0))],
)
def test_short_days_scale_targets_down(minutes: int, expected: tuple[int, int]) -> None:
    assert pace_target(Pace.BALANCED, minutes) == expected


def test_short_day_target_min_never_exceeds_max() -> None:
    for minutes in range(0, FULL_DAY_MINUTES, 15):
        for pace in Pace:
            low, high = pace_target(pace, minutes)

            assert 0 <= low <= high


def test_aliases_are_short_sequential_and_keep_place_ids() -> None:
    aliased = alias_candidates([candidate("geo-1"), candidate("geo-2")])

    assert [(c.ref, c.place_id) for c in aliased] == [("p1", "geo-1"), ("p2", "geo-2")]


def test_build_planning_context() -> None:
    context = planning_context(
        pace="packed", interests=["culture", "food"], special_requests="Quiet places"
    )

    assert context.city_name == "Lisbon"
    assert context.country == "Portugal"
    assert [d.day_number for d in context.days] == [1, 2, 3]
    assert all((d.target_min_stops, d.target_max_stops) == (4, 5) for d in context.days)
    assert context.days[0].date + timedelta(days=2) == context.days[2].date
    assert [c.ref for c in context.candidates] == ["p1", "p2", "p3"]
    assert context.preferences.special_requests == "Quiet places"
    assert isinstance(context.days[0].date, date)
