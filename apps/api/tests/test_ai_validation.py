import asyncio
from typing import Any

import pytest

from app.core.exceptions import AppError
from app.schemas.common import Category
from app.services.ai.base import (
    AIPlannerProvider,
    PlanningContext,
    PlanSelection,
)
from app.services.ai.validation import (
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    MIN_DURATION_MINUTES,
    ValidatedSelection,
    select_validated_places,
    validate_selection,
)
from app.services.trip_requests import TripRequests
from tests.test_ai_context import planning_context

# planning_context(): 3 full days, candidates p1 (culture), p2 (history), p3 (food venue).


def stop(ref: str, duration: int | None = 60, reason: str = "Fits.") -> dict[str, Any]:
    return {"ref": ref, "duration_minutes": duration, "reason": reason}


def day(number: int, stops: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"day_number": number, "theme": f"Theme {number}", "stops": stops, **extra}


def validate(days: list[dict[str, Any]], **extra: Any) -> ValidatedSelection:
    context = planning_context()
    selection = PlanSelection.model_validate({"days": days, **extra})

    return validate_selection(selection, context)


def all_days(*stops_per_day: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [day(n, s) for n, s in enumerate(stops_per_day, start=1)]


def stop_refs(result: ValidatedSelection) -> list[list[str]]:
    return [[s.candidate.ref for s in d.stops] for d in result.days]


# --- Refs -----------------------------------------------------------------------


def test_valid_selection_maps_refs_to_real_places_without_warnings() -> None:
    result = validate(all_days([stop("p1")], [stop("p2")], []))

    assert stop_refs(result) == [["p1"], ["p2"], []]
    assert result.days[0].stops[0].candidate.place_id == "geoapify-place-id-1"
    assert result.days[0].stops[0].candidate.category == Category.CULTURE
    assert result.warnings == []


def test_unknown_refs_are_dropped_with_one_warning() -> None:
    result = validate(all_days([stop("p1"), stop("p99"), stop("Prado")], [stop("x")], []))

    assert stop_refs(result) == [["p1"], [], []]
    assert result.warnings == ["Removed 3 suggested stops that were not known places."]


def test_single_unknown_ref_warning_is_singular() -> None:
    result = validate(all_days([stop("p1"), stop("p42")], [], []))

    assert result.warnings == ["Removed 1 suggested stop that was not a known place."]


def test_refs_are_stripped() -> None:
    assert stop_refs(validate(all_days([stop(" p1 ")], [], []))) == [["p1"], [], []]


def test_repeated_place_is_kept_once_with_warning() -> None:
    result = validate(all_days([stop("p1"), stop("p1")], [stop("p1"), stop("p2")], []))

    assert stop_refs(result) == [["p1"], ["p2"], []]
    assert result.warnings == [
        "Place 1 was suggested more than once; kept only once.",
        "Place 1 was suggested more than once; kept only once.",
    ]


# --- Durations ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (None, DEFAULT_DURATION_MINUTES),
        (0, DEFAULT_DURATION_MINUTES),
        (-5, DEFAULT_DURATION_MINUTES),
        (10, MIN_DURATION_MINUTES),
        (90, 90),
        (600, MAX_DURATION_MINUTES),
    ],
)
def test_durations_are_clamped(duration: int | None, expected: int) -> None:
    result = validate(all_days([stop("p1", duration)], [], []))

    assert result.days[0].stops[0].duration_minutes == expected


def test_missing_duration_in_llm_json_is_allowed() -> None:
    selection = PlanSelection.model_validate(
        {"days": [{"day_number": 1, "theme": "t", "stops": [{"ref": "p1", "reason": "r"}]}]}
    )

    assert selection.days[0].stops[0].duration_minutes is None


# --- Lunch ----------------------------------------------------------------------


def test_valid_lunch_is_kept() -> None:
    result = validate([day(1, [stop("p1")], lunch_ref="p3"), day(2, []), day(3, [])])

    assert result.days[0].lunch is not None
    assert result.days[0].lunch.ref == "p3"


@pytest.mark.parametrize(
    "lunch_ref",
    ["p99", "p2", "p1"],  # unknown, not a food venue, already a stop
)
def test_invalid_lunch_is_ignored_without_warning(lunch_ref: str) -> None:
    result = validate([day(1, [stop("p1")], lunch_ref=lunch_ref), day(2, []), day(3, [])])

    assert result.days[0].lunch is None
    assert result.warnings == []


def test_same_lunch_on_two_days_is_kept_once() -> None:
    result = validate(
        [day(1, [stop("p1")], lunch_ref="p3"), day(2, [stop("p2")], lunch_ref="p3"), day(3, [])]
    )

    assert result.days[0].lunch is not None
    assert result.days[1].lunch is None


# --- Days -----------------------------------------------------------------------


def test_missing_day_becomes_empty_with_warning() -> None:
    result = validate([day(1, [stop("p1")]), day(3, [stop("p2")])])

    assert [d.day_number for d in result.days] == [1, 2, 3]
    assert result.days[1].stops == []
    assert result.days[1].theme == "Day 2"
    assert result.warnings == ["Day 2 has no planned stops."]


def test_missing_day_with_zero_target_has_no_warning() -> None:
    context = planning_context()
    days = [
        d.model_copy(update={"target_min_stops": 0, "target_max_stops": 0}) for d in context.days
    ]
    context = context.model_copy(update={"days": days})
    selection = PlanSelection.model_validate({"days": [day(1, [stop("p1")])]})

    assert validate_selection(selection, context).warnings == []


def test_extra_and_duplicate_days_are_ignored() -> None:
    result = validate(
        [day(1, [stop("p1")]), day(1, [stop("p2")]), day(2, []), day(3, []), day(9, [])]
    )

    assert stop_refs(result) == [["p1"], [], []]


def test_days_follow_context_order_not_llm_order() -> None:
    result = validate([day(3, []), day(1, [stop("p1")]), day(2, [])])

    assert [d.day_number for d in result.days] == [1, 2, 3]
    assert stop_refs(result)[0] == ["p1"]


def test_blank_theme_defaults() -> None:
    result = validate([{**day(1, [stop("p1")]), "theme": "  "}, day(2, []), day(3, [])])

    assert result.days[0].theme == "Day 1"


# --- Requests -------------------------------------------------------------------


def test_unmet_requests_become_trimmed_unique_capped_warnings() -> None:
    notes = ["  No seaside places among the options. ", "No seaside places among the options.", ""]
    notes += [f"Note {i}" for i in range(10)]

    result = validate(all_days([stop("p1")], [], []), unmet_requests=notes)

    assert result.warnings[0] == "No seaside places among the options."
    assert len(result.warnings) == 5


def context_with_requested(requested_for: str) -> PlanningContext:
    context = planning_context()
    first = context.candidates[0].model_copy(update={"requested_for": requested_for})

    return context.model_copy(update={"candidates": [first, *context.candidates[1:]]})


@pytest.mark.parametrize(
    ("requested_for", "warning"),
    [
        ("Prado Museum", "Prado Museum was requested but couldn't be fitted into the plan."),
        ("beach", "A beach was requested but couldn't be fitted into the plan."),
    ],
)
def test_unused_requested_place_warns(requested_for: str, warning: str) -> None:
    selection = PlanSelection.model_validate({"days": all_days([stop("p2")], [], [])})

    result = validate_selection(selection, context_with_requested(requested_for))

    assert result.warnings == [warning]


def test_used_requested_place_does_not_warn() -> None:
    selection = PlanSelection.model_validate({"days": all_days([stop("p1")], [], [])})

    assert validate_selection(selection, context_with_requested("Prado Museum")).warnings == []


# --- Retry ----------------------------------------------------------------------


class ScriptedProvider(AIPlannerProvider):
    """Returns (or raises) the scripted answers in order and counts calls."""

    name = "scripted"
    model = "scripted"

    def __init__(self, *answers: PlanSelection | AppError) -> None:
        self.answers = list(answers)
        self.calls = 0

    async def extract_requests(self, special_requests: str, city_name: str) -> TripRequests:
        return TripRequests()

    async def select_places(self, context: PlanningContext) -> PlanSelection:
        answer = self.answers[self.calls]
        self.calls += 1

        if isinstance(answer, AppError):
            raise answer

        return answer


GOOD = PlanSelection.model_validate({"days": all_days([stop("p1")], [], [])})
EMPTY = PlanSelection.model_validate({"days": all_days([stop("p99")], [], [])})


def llm_error(code: str, status_code: int) -> AppError:
    return AppError("error", code=code, status_code=status_code)


def run_validated(provider: ScriptedProvider) -> ValidatedSelection:
    return asyncio.run(select_validated_places(provider, planning_context()))


def test_good_answer_needs_one_call() -> None:
    provider = ScriptedProvider(GOOD)

    assert run_validated(provider).stop_count == 1
    assert provider.calls == 1


@pytest.mark.parametrize("first", [EMPTY, llm_error("llm_invalid_output", 502)])
def test_retries_once_after_empty_or_unreadable_answer(first: PlanSelection | AppError) -> None:
    provider = ScriptedProvider(first, GOOD)

    assert run_validated(provider).stop_count == 1
    assert provider.calls == 2


@pytest.mark.parametrize("second", [EMPTY, llm_error("llm_invalid_output", 502)])
def test_two_failures_is_llm_invalid_output(second: PlanSelection | AppError) -> None:
    provider = ScriptedProvider(EMPTY, second, GOOD)

    with pytest.raises(AppError) as exc_info:
        run_validated(provider)

    assert (exc_info.value.code, exc_info.value.status_code) == ("llm_invalid_output", 502)
    assert provider.calls == 2


@pytest.mark.parametrize(
    "error",
    [
        llm_error("upstream_unavailable", 503),
        llm_error("upstream_error", 502),
        llm_error("configuration_error", 500),
    ],
)
def test_provider_errors_are_not_retried(error: AppError) -> None:
    provider = ScriptedProvider(error, GOOD)

    with pytest.raises(AppError) as exc_info:
        run_validated(provider)

    assert exc_info.value.code == error.code
    assert provider.calls == 1
