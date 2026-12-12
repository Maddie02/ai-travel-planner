from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.itinerary import GenerateTripRequest, utc_today


def valid_request(**overrides: Any) -> dict[str, Any]:
    start = utc_today() + timedelta(days=30)
    data: dict[str, Any] = {
        "city_id": "example-city-id",
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=2)).isoformat(),
        "arrival_time": None,
        "departure_time": None,
        "traveler_type": "couple",
        "adult_count": 2,
        "children_ages": [],
        "interests": ["culture"],
        "pace": "balanced",
        "budget": "mid_range",
        "transport": "walking",
        "special_requests": None,
    }
    data.update(overrides)
    return data


def error_fields(data: dict[str, Any]) -> set[str]:
    with pytest.raises(ValidationError) as exc_info:
        GenerateTripRequest.model_validate(data)
    return {str(error["loc"][0]) for error in exc_info.value.errors()}


def days_from_now(days: int) -> str:
    return (utc_today() + timedelta(days=days)).isoformat()


def test_valid_request_passes() -> None:
    request = GenerateTripRequest.model_validate(valid_request())

    assert request.trip_days == 3


# --- City -------------------------------------------------------------------


@pytest.mark.parametrize("city_id", ["", "   "])
def test_blank_city_id_is_rejected(city_id: str) -> None:
    assert error_fields(valid_request(city_id=city_id)) == {"city_id"}


def test_unknown_field_is_rejected() -> None:
    assert error_fields(valid_request(city="Lisbon")) == {"city"}


# --- Dates ------------------------------------------------------------------


def test_one_day_trip_is_valid() -> None:
    day = days_from_now(10)
    assert GenerateTripRequest.model_validate(valid_request(start_date=day, end_date=day))


def test_five_day_trip_is_valid() -> None:
    request = GenerateTripRequest.model_validate(
        valid_request(start_date=days_from_now(10), end_date=days_from_now(14))
    )
    assert request.trip_days == 5


def test_six_day_trip_is_rejected() -> None:
    data = valid_request(start_date=days_from_now(10), end_date=days_from_now(15))
    assert error_fields(data) == {"end_date"}


def test_end_before_start_is_rejected() -> None:
    data = valid_request(start_date=days_from_now(10), end_date=days_from_now(9))
    assert error_fields(data) == {"end_date"}


def test_start_yesterday_is_allowed_for_timezones() -> None:
    data = valid_request(start_date=days_from_now(-1), end_date=days_from_now(0))
    assert GenerateTripRequest.model_validate(data)


def test_start_two_days_ago_is_rejected() -> None:
    data = valid_request(start_date=days_from_now(-2), end_date=days_from_now(0))
    assert error_fields(data) == {"start_date"}


# --- Times ------------------------------------------------------------------


@pytest.mark.parametrize("value", ["9:00", "24:00", "12:60", "12:00:00", "noon"])
def test_invalid_time_format_is_rejected(value: str) -> None:
    assert error_fields(valid_request(arrival_time=value)) == {"arrival_time"}


def test_one_day_trip_departure_must_be_after_arrival() -> None:
    day = days_from_now(10)
    data = valid_request(start_date=day, end_date=day, arrival_time="15:00", departure_time="15:00")
    assert error_fields(data) == {"departure_time"}


def test_one_day_trip_with_valid_times_passes() -> None:
    day = days_from_now(10)
    data = valid_request(start_date=day, end_date=day, arrival_time="10:00", departure_time="18:00")
    assert GenerateTripRequest.model_validate(data)


def test_multi_day_trip_allows_departure_earlier_than_arrival_time() -> None:
    data = valid_request(arrival_time="15:00", departure_time="10:00")
    assert GenerateTripRequest.model_validate(data)


# --- Travelers --------------------------------------------------------------


@pytest.mark.parametrize(
    ("traveler_type", "adults"),
    [("solo", 1), ("couple", 2), ("family", 1), ("family", 10), ("friends", 2), ("friends", 10)],
)
def test_valid_adult_counts(traveler_type: str, adults: int) -> None:
    data = valid_request(traveler_type=traveler_type, adult_count=adults)
    assert GenerateTripRequest.model_validate(data)


@pytest.mark.parametrize(
    ("traveler_type", "adults"),
    [("solo", 2), ("couple", 1), ("couple", 3), ("family", 11), ("friends", 1), ("family", 0)],
)
def test_invalid_adult_counts(traveler_type: str, adults: int) -> None:
    data = valid_request(traveler_type=traveler_type, adult_count=adults)
    assert error_fields(data) == {"adult_count"}


def test_family_can_have_children() -> None:
    data = valid_request(traveler_type="family", adult_count=2, children_ages=[0, 4, 17])
    assert GenerateTripRequest.model_validate(data).children_ages == [0, 4, 17]


@pytest.mark.parametrize("traveler_type", ["solo", "couple", "friends"])
def test_children_only_allowed_for_family(traveler_type: str) -> None:
    adults = {"solo": 1, "couple": 2, "friends": 2}[traveler_type]
    data = valid_request(traveler_type=traveler_type, adult_count=adults, children_ages=[5])
    assert error_fields(data) == {"children_ages"}


@pytest.mark.parametrize("ages", [[18], [-1], [1] * 11])
def test_invalid_children_ages(ages: list[int]) -> None:
    data = valid_request(traveler_type="family", adult_count=2, children_ages=ages)
    assert error_fields(data) == {"children_ages"}


# --- Interests and preferences ----------------------------------------------


def test_at_least_one_interest_required() -> None:
    assert error_fields(valid_request(interests=[])) == {"interests"}


def test_unknown_interest_is_rejected() -> None:
    assert error_fields(valid_request(interests=["beaches"])) == {"interests"}


def test_duplicate_interests_are_removed() -> None:
    request = GenerateTripRequest.model_validate(
        valid_request(interests=["food", "culture", "food"])
    )
    assert request.interests == ["food", "culture"]


@pytest.mark.parametrize(
    ("field", "value"),
    [("pace", "slow"), ("budget", "luxury"), ("transport", "car"), ("traveler_type", "partner")],
)
def test_unknown_enum_values_are_rejected(field: str, value: str) -> None:
    assert field in error_fields(valid_request(**{field: value}))


def test_special_requests_limit() -> None:
    assert GenerateTripRequest.model_validate(valid_request(special_requests="a" * 500))
    assert error_fields(valid_request(special_requests="a" * 501)) == {"special_requests"}


def test_blank_special_requests_become_none() -> None:
    request = GenerateTripRequest.model_validate(valid_request(special_requests="   "))
    assert request.special_requests is None
