"""Request/response models for POST /api/itineraries/generate.

Validation rules come from docs/TRIP_WIZARD_SPEC.md. Cross-field rules are implemented as
field validators (not model validators) so a 422 error points at the exact field the
frontend should highlight.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from app.schemas.common import (
    Budget,
    Category,
    Interest,
    Latitude,
    LegSource,
    LocalTime,
    Longitude,
    MealType,
    Pace,
    ResponseModel,
    Transport,
    TravelerType,
)
from app.schemas.examples import GENERATE_REQUEST_EXAMPLE, GENERATE_RESPONSE_EXAMPLE

MAX_TRIP_DAYS = 5
MAX_ADULTS = 10
MAX_CHILDREN = 10
MAX_SPECIAL_REQUESTS_LENGTH = 500

# Allowed adult counts per traveler type (inclusive).
ADULT_LIMITS: dict[TravelerType, tuple[int, int]] = {
    TravelerType.SOLO: (1, 1),
    TravelerType.COUPLE: (2, 2),
    TravelerType.FAMILY: (1, MAX_ADULTS),
    TravelerType.FRIENDS: (2, MAX_ADULTS),
}

ChildAge = Annotated[int, Field(ge=0, le=17)]


def utc_today() -> date:
    return datetime.now(UTC).date()


class GenerateTripRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [GENERATE_REQUEST_EXAMPLE]},
    )

    city_id: str = Field(min_length=1, max_length=256, description="`id` from city search.")
    start_date: date
    end_date: date
    arrival_time: LocalTime | None = None
    departure_time: LocalTime | None = None
    traveler_type: TravelerType
    adult_count: int = Field(ge=1, le=MAX_ADULTS)
    children_ages: list[ChildAge] = Field(default_factory=list, max_length=MAX_CHILDREN)
    interests: list[Interest] = Field(min_length=1)
    pace: Pace
    budget: Budget
    transport: Transport
    special_requests: str | None = Field(default=None, max_length=MAX_SPECIAL_REQUESTS_LENGTH)

    @field_validator("city_id")
    @classmethod
    def _city_id_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("City is required.")
        return value

    @field_validator("start_date")
    @classmethod
    def _start_not_in_past(cls, value: date) -> date:
        # One day of tolerance so the destination's timezone never blocks a valid trip.
        if value < utc_today() - timedelta(days=1):
            raise ValueError("Start date cannot be in the past.")
        return value

    @field_validator("end_date")
    @classmethod
    def _trip_length(cls, value: date, info: ValidationInfo) -> date:
        start = info.data.get("start_date")
        if start is None:
            return value
        if value < start:
            raise ValueError("End date cannot be before the start date.")
        days = (value - start).days + 1
        if days > MAX_TRIP_DAYS:
            raise ValueError(f"Trips can be at most {MAX_TRIP_DAYS} days long.")
        return value

    @field_validator("departure_time")
    @classmethod
    def _departure_after_arrival_on_one_day_trip(
        cls, value: str | None, info: ValidationInfo
    ) -> str | None:
        arrival = info.data.get("arrival_time")
        start, end = info.data.get("start_date"), info.data.get("end_date")
        one_day = start is not None and start == end
        if value is not None and arrival is not None and one_day and value <= arrival:
            raise ValueError("Departure time must be later than arrival time on a one-day trip.")
        return value

    @field_validator("adult_count")
    @classmethod
    def _adults_match_traveler_type(cls, value: int, info: ValidationInfo) -> int:
        traveler_type = info.data.get("traveler_type")
        if traveler_type is None:
            return value
        low, high = ADULT_LIMITS[traveler_type]
        if not low <= value <= high:
            expected = str(low) if low == high else f"{low}–{high}"
            raise ValueError(f"Adult count for '{traveler_type}' must be {expected}.")
        return value

    @field_validator("children_ages")
    @classmethod
    def _children_only_for_family(cls, value: list[int], info: ValidationInfo) -> list[int]:
        traveler_type = info.data.get("traveler_type")
        if value and traveler_type is not None and traveler_type != TravelerType.FAMILY:
            raise ValueError("Children can only be added for family trips.")
        return value

    @field_validator("interests")
    @classmethod
    def _dedupe_interests(cls, value: list[Interest]) -> list[Interest]:
        return list(dict.fromkeys(value))

    @field_validator("special_requests")
    @classmethod
    def _blank_special_requests_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @property
    def trip_days(self) -> int:
        return (self.end_date - self.start_date).days + 1


# ---------------------------------------------------------------------------
# Response
# ---------------------------------------------------------------------------


class Destination(ResponseModel):
    id: str
    name: str
    country: str
    latitude: Latitude
    longitude: Longitude


class Visit(ResponseModel):
    order: int = Field(ge=1, description="1-based; matches the numbered map marker.")
    place_id: str = Field(description="Geoapify place_id. Always a real candidate place.")
    name: str
    category: Category
    meal: MealType | None = Field(
        description="Set for a meal stop (the optional lunch); null for sightseeing stops."
    )
    latitude: Latitude
    longitude: Longitude
    address: str | None
    start_time: LocalTime
    end_time: LocalTime
    duration_minutes: int = Field(gt=0)
    description: str
    opening_hours: str | None = Field(
        description="Raw, unverified provider text (OpenStreetMap format); null if unknown."
    )
    website: str | None


class TravelLeg(ResponseModel):
    from_place_id: str
    to_place_id: str
    mode: Transport = Field(
        description="How this leg is travelled: the trip's transport, or walking for short hops."
    )
    source: LegSource
    duration_minutes: int = Field(ge=0, description="Estimate.")
    distance_meters: int = Field(ge=0, description="Estimate.")


class RouteGeometry(ResponseModel):
    """GeoJSON MultiLineString; one line per travel leg. Positions are [longitude, latitude]."""

    type: Literal["MultiLineString"] = "MultiLineString"
    coordinates: list[list[tuple[float, float]]]


class ItineraryDay(ResponseModel):
    day_number: int = Field(ge=1)
    date: date
    window_start: LocalTime = Field(description="Start of the planning window used.")
    window_end: LocalTime = Field(description="End of the planning window used.")
    theme: str | None
    visits: list[Visit]
    travel_legs: list[TravelLeg] = Field(description="len(visits) - 1 items, in order.")
    route_geometry: RouteGeometry | None = Field(description="Null if routing was unavailable.")
    warnings: list[str] = Field(default_factory=list)


class GenerationMeta(ResponseModel):
    llm_provider: str
    llm_model: str


class GenerateTripResponse(ResponseModel):
    model_config = ConfigDict(
        json_schema_serialization_defaults_required=True,
        json_schema_extra={"examples": [GENERATE_RESPONSE_EXAMPLE]},
    )

    destination: Destination
    start_date: date
    end_date: date
    days: list[ItineraryDay]
    warnings: list[str] = Field(default_factory=list)
    meta: GenerationMeta
