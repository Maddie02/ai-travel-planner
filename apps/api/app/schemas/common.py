"""Shared types for the trip API contract (see docs/AI_PLANNING_ARCHITECTURE.md)."""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Local wall-clock time "HH:mm" (24h). Kept as a string so the JSON contract is exactly
# "14:00", not "14:00:00". Zero-padded values compare correctly as strings.
LocalTime = Annotated[
    str,
    StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$"),
    Field(examples=["13:00"], description='Local time in 24h "HH:mm" format.'),
]


class ResponseModel(BaseModel):
    """Base for response models: fields with defaults are always present in responses, so mark
    them as required in the OpenAPI schema (generated TypeScript types are then non-optional).
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class TravelerType(StrEnum):
    SOLO = "solo"
    COUPLE = "couple"
    FAMILY = "family"
    FRIENDS = "friends"


class Interest(StrEnum):
    CULTURE = "culture"
    HISTORY = "history"
    FOOD = "food"
    NATURE = "nature"
    SHOPPING = "shopping"
    NIGHTLIFE = "nightlife"


class Category(StrEnum):
    """Category of a visit: one of the interests, or `other`."""

    CULTURE = "culture"
    HISTORY = "history"
    FOOD = "food"
    NATURE = "nature"
    SHOPPING = "shopping"
    NIGHTLIFE = "nightlife"
    OTHER = "other"


class Pace(StrEnum):
    RELAXED = "relaxed"
    BALANCED = "balanced"
    PACKED = "packed"


class Budget(StrEnum):
    BUDGET = "budget"
    MID_RANGE = "mid_range"
    PREMIUM = "premium"


class Transport(StrEnum):
    WALKING = "walking"
    PUBLIC_TRANSPORT = "public_transport"
    DRIVING = "driving"


class MealType(StrEnum):
    """Which meal a meal stop is. Dinner comes with #65 / #66; breakfast is not planned."""

    LUNCH = "lunch"
    DINNER = "dinner"


class LegSource(StrEnum):
    """Where a travel estimate comes from."""

    ROUTING = "routing"  # Geoapify Routing
    STRAIGHT_LINE = "straight_line"  # Fallback estimate from straight-line distance
