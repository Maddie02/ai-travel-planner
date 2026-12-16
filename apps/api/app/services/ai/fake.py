"""Deterministic provider for tests and local development without an LLM key."""

from app.services.ai.base import (
    AIPlannerProvider,
    DaySelection,
    PlanningContext,
    PlanSelection,
    SelectedStop,
)
from app.services.trip_requests import TripRequests, keyword_place_types

FAKE_DURATION_MINUTES = 60


class FakePlannerProvider(AIPlannerProvider):
    """Fills each day with the next unused candidates, in list order. No network calls."""

    name = "fake"
    model = "fake-planner"

    async def extract_requests(self, special_requests: str, city_name: str) -> TripRequests:
        """Keyword match for place types only; named places need a real LLM."""
        return TripRequests(place_types=keyword_place_types(special_requests)).cleaned()

    async def select_places(self, context: PlanningContext) -> PlanSelection:
        main = [c for c in context.candidates if not c.is_food_venue]
        food = [c for c in context.candidates if c.is_food_venue]
        days = []

        for day in context.days:
            stops = [
                SelectedStop(
                    ref=candidate.ref,
                    duration_minutes=FAKE_DURATION_MINUTES,
                    reason=f"Matches your interest in {candidate.category.value}.",
                )
                for candidate in main[: day.target_max_stops]
            ]
            main = main[day.target_max_stops :]

            lunch_ref = food.pop(0).ref if food and stops else None

            days.append(
                DaySelection(
                    day_number=day.day_number,
                    theme=f"Day {day.day_number} in {context.city_name}",
                    stops=stops,
                    lunch_ref=lunch_ref,
                )
            )

        return PlanSelection(days=days)
