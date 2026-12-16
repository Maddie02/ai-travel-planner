"""Build a provider-independent PlanningContext from validated inputs."""

from datetime import date

from app.schemas.common import Pace
from app.schemas.itinerary import Destination, GenerateTripRequest
from app.services.ai.base import (
    PlanCandidate,
    PlanningContext,
    PlanningDay,
    TravelerPreferences,
)
from app.services.places import Candidate

FULL_DAY_MINUTES = 10 * 60  # Default 09:00-19:00 window.

# Main stops per full day (docs/TRIP_WIZARD_SPEC.md). Targets, not quotas.
PACE_TARGETS: dict[Pace, tuple[int, int]] = {
    Pace.RELAXED: (2, 3),
    Pace.BALANCED: (3, 4),
    Pace.PACKED: (4, 5),
}


def pace_target(pace: Pace, available_minutes: int) -> tuple[int, int]:
    """Stop target for a day, scaled down for days shorter than a full day."""
    low, high = PACE_TARGETS[pace]

    if available_minutes >= FULL_DAY_MINUTES:
        return low, high

    share = max(available_minutes, 0) / FULL_DAY_MINUTES
    scaled_high = round(high * share)
    scaled_low = min(round(low * share), scaled_high)

    return scaled_low, scaled_high


def build_planning_context(
    request: GenerateTripRequest,
    city: Destination,
    candidates: list[Candidate],
    day_minutes: list[tuple[date, int]],
) -> PlanningContext:
    """`day_minutes`: (date, available minutes) per trip day, from the day windows (#40)."""
    days = []

    for number, (day, minutes) in enumerate(day_minutes, start=1):
        low, high = pace_target(request.pace, minutes)
        days.append(
            PlanningDay(
                day_number=number,
                date=day,
                available_minutes=minutes,
                target_min_stops=low,
                target_max_stops=high,
            )
        )

    return PlanningContext(
        city_name=city.name,
        country=city.country,
        preferences=TravelerPreferences(
            traveler_type=request.traveler_type,
            adult_count=request.adult_count,
            children_ages=request.children_ages,
            interests=request.interests,
            pace=request.pace,
            budget=request.budget,
            transport=request.transport,
            special_requests=request.special_requests,
        ),
        days=days,
        candidates=alias_candidates(candidates),
    )


def alias_candidates(candidates: list[Candidate]) -> list[PlanCandidate]:
    """Give each candidate a short alias (`p1`, `p2`, ...) to send to the LLM."""
    return [
        PlanCandidate(
            ref=f"p{index}",
            place_id=candidate.place_id,
            name=candidate.name,
            category=candidate.category,
            is_food_venue=candidate.is_food_venue,
            latitude=candidate.latitude,
            longitude=candidate.longitude,
            requested_for=candidate.requested_for,
        )
        for index, candidate in enumerate(candidates, start=1)
    ]
