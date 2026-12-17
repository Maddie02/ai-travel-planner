"""Provider-independent AI planning types and interface (see docs/AI_PLANNING_ARCHITECTURE.md).

The LLM only sees candidates by short alias (`p1`, `p2`, ...) and must answer with those
aliases. Mapping aliases back to real places and validating the answer: `validation.py`.
"""

from abc import ABC, abstractmethod
from datetime import date

from pydantic import BaseModel, Field

from app.schemas.common import Budget, Category, Interest, Pace, Transport, TravelerType
from app.services.trip_requests import TripRequests

# --- Input ------------------------------------------------------------------


class PlanCandidate(BaseModel):
    """A candidate place as shown to the LLM. `ref` is the alias the LLM must answer with."""

    ref: str
    place_id: str  # Never sent to the LLM; used to map the answer back.
    name: str
    category: Category
    is_food_venue: bool
    latitude: float
    longitude: float
    requested_for: str | None = None  # Set if added to fulfil a special request.


class PlanningDay(BaseModel):
    day_number: int
    date: date
    available_minutes: int = Field(ge=0, description="Length of the day's planning window.")
    target_min_stops: int = Field(ge=0)
    target_max_stops: int = Field(ge=0)


class TravelerPreferences(BaseModel):
    traveler_type: TravelerType
    adult_count: int
    children_ages: list[int]
    interests: list[Interest]
    pace: Pace
    budget: Budget
    transport: Transport
    special_requests: str | None


class PlanningContext(BaseModel):
    city_name: str
    country: str
    preferences: TravelerPreferences
    days: list[PlanningDay]
    candidates: list[PlanCandidate]


# --- Output (what the LLM returns) -------------------------------------------
# Kept deliberately simple so it works as a structured-output schema. Bounds and references
# are checked afterwards (#39), never trusted from the model.


class SelectedStop(BaseModel):
    ref: str = Field(description="Alias of a candidate, e.g. 'p3'. Only given refs are allowed.")
    duration_minutes: int | None = Field(
        default=None, description="Suggested visit duration in minutes."
    )
    reason: str = Field(description="One short sentence: why this stop fits the traveler.")


class DaySelection(BaseModel):
    day_number: int
    theme: str = Field(description="Short day title, e.g. 'Historic center and riverside'.")
    stops: list[SelectedStop] = Field(description="Main stops in suggested visiting order.")
    lunch_ref: str | None = Field(
        default=None, description="Optional food venue ref for lunch, near the day's stops."
    )


class PlanSelection(BaseModel):
    days: list[DaySelection]
    unmet_requests: list[str] = Field(
        default_factory=list,
        description=(
            "Special requests that could not be fulfilled with the given candidates, "
            "e.g. 'No seaside places among the options.' Empty if all were fulfilled."
        ),
    )


# --- Provider interface -------------------------------------------------------


class AIPlannerProvider(ABC):
    """Implemented by each LLM provider. Swapping providers needs a new class + config only."""

    name: str
    model: str

    @abstractmethod
    async def extract_requests(self, special_requests: str, city_name: str) -> TripRequests:
        """Named places and place types the traveler explicitly asks for (#61).

        Same errors as `select_places`.
        """

    @abstractmethod
    async def select_places(self, context: PlanningContext) -> PlanSelection:
        """Choose and group candidate refs into days.

        Raises AppError with `upstream_unavailable`, `upstream_error`, `llm_invalid_output`,
        or `configuration_error`.
        """
