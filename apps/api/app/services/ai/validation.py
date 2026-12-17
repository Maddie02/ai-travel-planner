"""Validate the LLM's place selection before anything uses it (#39).

Rules (docs/AI_PLANNING_ARCHITECTURE.md, generation flow step 6):
- Only candidate refs survive; unknown refs and repeated places are dropped with a warning.
- Visit durations are clamped to 30-180 minutes (60 if missing).
- An invalid lunch is ignored silently (lunch is optional).
- Missing days become empty days (warning if the day had a stop target); extra days are ignored.
- `unmet_requests` and unused requested places become warnings.
- If no valid stop remains in the whole trip (or the answer is unreadable), the LLM is asked
  once more; a second failure is `502 llm_invalid_output`.
"""

import logging

from fastapi import status
from pydantic import BaseModel

from app.core.exceptions import AppError
from app.services.ai.base import (
    AIPlannerProvider,
    PlanCandidate,
    PlanningContext,
    PlanSelection,
)
from app.services.trip_requests import PlaceType

logger = logging.getLogger(__name__)

MIN_DURATION_MINUTES = 30
MAX_DURATION_MINUTES = 180
DEFAULT_DURATION_MINUTES = 60
MAX_UNMET_REQUESTS = 5
MAX_ATTEMPTS = 2  # The first call plus one retry.


class ValidatedStop(BaseModel):
    candidate: PlanCandidate
    duration_minutes: int
    reason: str


class ValidatedDay(BaseModel):
    day_number: int
    theme: str
    stops: list[ValidatedStop]
    lunch: PlanCandidate | None


class ValidatedSelection(BaseModel):
    days: list[ValidatedDay]
    warnings: list[str]

    @property
    def stop_count(self) -> int:
        return sum(len(day.stops) for day in self.days)


def validate_selection(selection: PlanSelection, context: PlanningContext) -> ValidatedSelection:
    """Clean the LLM answer. Pure function: no network, never raises for bad content."""
    by_ref = {candidate.ref: candidate for candidate in context.candidates}
    answered = {}

    for day in selection.days:
        # First answer per day number wins; extra or duplicate days are ignored.
        answered.setdefault(day.day_number, day)

    warnings: list[str] = []
    used: set[str] = set()
    unknown_refs = 0
    days: list[ValidatedDay] = []

    for planned in context.days:
        day = answered.get(planned.day_number)

        if day is None:
            if planned.target_max_stops > 0:
                warnings.append(f"Day {planned.day_number} has no planned stops.")

            days.append(
                ValidatedDay(
                    day_number=planned.day_number,
                    theme=f"Day {planned.day_number}",
                    stops=[],
                    lunch=None,
                )
            )

            continue

        stops: list[ValidatedStop] = []

        for stop in day.stops:
            candidate = by_ref.get(stop.ref.strip())

            if candidate is None:
                unknown_refs += 1
                continue

            if candidate.ref in used:
                warnings.append(f"{candidate.name} was suggested more than once; kept only once.")
                continue

            used.add(candidate.ref)
            stops.append(
                ValidatedStop(
                    candidate=candidate,
                    duration_minutes=_clamp_duration(stop.duration_minutes),
                    reason=stop.reason.strip(),
                )
            )

        days.append(
            ValidatedDay(
                day_number=planned.day_number,
                theme=day.theme.strip() or f"Day {planned.day_number}",
                stops=stops,
                lunch=_valid_lunch(day.lunch_ref, by_ref, used),
            )
        )

    if unknown_refs == 1:
        warnings.append("Removed 1 suggested stop that was not a known place.")
    elif unknown_refs > 1:
        warnings.append(f"Removed {unknown_refs} suggested stops that were not known places.")

    warnings.extend(_request_warnings(selection, context, used))

    return ValidatedSelection(days=days, warnings=warnings)


async def select_validated_places(
    provider: AIPlannerProvider, context: PlanningContext
) -> ValidatedSelection:
    """Ask the LLM and validate; retry once if the answer is unusable."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            selection = await provider.select_places(context)
        except AppError as exc:
            # Only a bad answer is worth asking again; busy/timeout/key errors are not retried.
            if exc.code != "llm_invalid_output":
                raise

            logger.warning("LLM answer unreadable (attempt %s of %s)", attempt, MAX_ATTEMPTS)
            continue

        validated = validate_selection(selection, context)

        if validated.stop_count > 0:
            return validated

        logger.warning("LLM answer had no valid stops (attempt %s of %s)", attempt, MAX_ATTEMPTS)

    raise AppError(
        "The AI could not produce a valid itinerary. Please try again.",
        code="llm_invalid_output",
        status_code=status.HTTP_502_BAD_GATEWAY,
    )


def _clamp_duration(minutes: int | None) -> int:
    if minutes is None or minutes <= 0:
        return DEFAULT_DURATION_MINUTES

    return max(MIN_DURATION_MINUTES, min(MAX_DURATION_MINUTES, minutes))


def _valid_lunch(
    ref: str | None, by_ref: dict[str, PlanCandidate], used: set[str]
) -> PlanCandidate | None:
    """A food venue not already used as a stop or lunch; otherwise no lunch (no warning)."""
    candidate = by_ref.get(ref.strip()) if ref else None

    if candidate is None or not candidate.is_food_venue or candidate.ref in used:
        return None

    used.add(candidate.ref)

    return candidate


def _request_warnings(
    selection: PlanSelection, context: PlanningContext, used: set[str]
) -> list[str]:
    warnings: list[str] = []

    for note in selection.unmet_requests:
        note = note.strip()

        if note and note not in warnings and len(warnings) < MAX_UNMET_REQUESTS:
            warnings.append(note)

    # Requested places (#61) the LLM did not use, one warning per request.
    used_requests = {c.requested_for for c in context.candidates if c.ref in used}
    unused_requests = []

    for candidate in context.candidates:
        request = candidate.requested_for

        if request and request not in used_requests and request not in unused_requests:
            unused_requests.append(request)

    for request in unused_requests:
        # Place-type requests are stored as the type value, e.g. "beach" -> "A beach".
        label = f"A {request}" if request in set(PlaceType) else request
        warnings.append(f"{label} was requested but couldn't be fitted into the plan.")

    return warnings
