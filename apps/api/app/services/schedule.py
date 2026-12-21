"""Day windows and the simple MVP scheduler (#40).

Turns the validated LLM selection (#39) into a realistic timeline per day. Pure functions:
no network access, no randomness, so every rule is unit-testable.

Pipeline:

1. `day_windows`: when each day's sightseeing may start and must end.
2. `plan_day` / `plan_trip`, per day (no times yet):
   a. order the stops by nearest neighbor, starting at the LLM's first stop;
   b. insert the optional lunch after the first stop that ends around noon;
   c. estimate each leg from straight-line distance (`geo.py`).
3. Routing (`routing.py`, #41) replaces the estimated legs with real ones when it can.
4. `fit_day`: assign start/end times from the legs and drop stops that would end after the
   window, with a warning naming them.

`schedule_day` / `schedule_trip` run 2 + 4 with estimates only (no routing).

Conventions:
- Times are plain `int` minutes since local midnight (e.g. 570 = 09:30). They are only
  converted to "HH:mm" strings for the response (`format_time`). Using minutes keeps the
  arithmetic simple and avoids date/timezone issues: everything is the destination's local
  time and nothing ever crosses midnight.
- All times sit on 15-minute slots (`SLOT_MINUTES`), so the timeline reads like a plan
  ("10:15-11:45") and travel gets a few minutes of slack. Legs still report the exact
  estimated minutes.

Rules: docs/TRIP_WIZARD_SPEC.md (Planning windows) and docs/AI_PLANNING_ARCHITECTURE.md
(Scheduling). Not in scope: opening hours, route optimization (2-opt, OR-Tools).
"""

import math
from datetime import date, timedelta

from pydantic import BaseModel

from app.schemas.common import Budget, LegSource, Pace, Transport
from app.services.ai.base import PlanCandidate
from app.services.ai.validation import ValidatedDay, ValidatedSelection
from app.services.geo import estimate_travel, haversine_km

# Timeline granularity: every start/end time is a multiple of this.
SLOT_MINUTES = 15

# Default sightseeing window when no arrival/departure applies.
DAY_START = 9 * 60  # 09:00
DAY_END = 19 * 60  # 19:00

# Time to get from the airport/station into the city, and back before leaving.
ARRIVAL_BUFFER_MINUTES = 60
DEPARTURE_BUFFER_MINUTES = 90

# Shorter windows are not worth planning: the day gets no stops and a warning.
MIN_WINDOW_MINUTES = 60

# Lunch follows the first stop that ends in [LUNCH_FROM, LUNCH_UNTIL).
LUNCH_FROM = 12 * 60  # 12:00
LUNCH_UNTIL = 14 * 60  # 14:00
LUNCH_MINUTES = 90  # Default sit-down lunch.
LONG_LUNCH_MINUTES = 120  # Relaxed pace or premium budget.


# --- Time helpers ------------------------------------------------------------


def parse_time(value: str) -> int:
    """Convert a validated "HH:mm" string to minutes since midnight ("13:30" -> 810)."""
    hours, minutes = value.split(":")

    return int(hours) * 60 + int(minutes)


def format_time(minutes: int) -> str:
    """Convert minutes since midnight to "HH:mm" (810 -> "13:30")."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def ceil_slot(minutes: int) -> int:
    """Round up to the next 15-minute slot (601 -> 615; 600 stays 600).

    Used for starts and durations, so nothing is planned too tight.
    """
    return math.ceil(minutes / SLOT_MINUTES) * SLOT_MINUTES


def floor_slot(minutes: int) -> int:
    """Round down to the previous 15-minute slot (614 -> 600).

    Used for window ends, so the window never grows past a deadline (e.g. departure).
    """
    return minutes // SLOT_MINUTES * SLOT_MINUTES


# --- Day windows -------------------------------------------------------------


class DayWindow(BaseModel):
    """The time range in which stops may be planned on one trip day.

    `start` / `end` are minutes since midnight. The window is returned to the user as
    `window_start` / `window_end`, so they can see the assumption we planned with.
    """

    day_number: int  # 1-based.
    date: date
    start: int
    end: int
    # Set when the window is shorter than `MIN_WINDOW_MINUTES`: the day gets no stops and
    # this text is shown as the day's warning.
    warning: str | None = None

    @property
    def minutes(self) -> int:
        """Plannable minutes; 0 for a too-short day.

        This feeds the LLM's per-day stop target (`build_planning_context`), so a 0 here
        means the LLM is not asked to fill the day.
        """
        return 0 if self.warning else self.end - self.start

    @property
    def start_time(self) -> str:
        return format_time(self.start)

    @property
    def end_time(self) -> str:
        return format_time(self.end)


def day_windows(
    start_date: date,
    end_date: date,
    arrival_time: str | None = None,
    departure_time: str | None = None,
) -> list[DayWindow]:
    """Compute the sightseeing window for every day of the trip.

    Rules (TRIP_WIZARD_SPEC, Planning windows):
    - Every day defaults to 09:00-19:00.
    - First day: starts no earlier than arrival + 60 min (rounded up to a slot).
    - Last day: ends no later than departure - 90 min (rounded down to a slot).
    - A one-day trip applies both. Both are clipped to the default window: arriving at
      06:00 still starts at 09:00, leaving at 22:00 still ends at 19:00.
    - If less than 60 minutes remain, the day gets `warning` set and `minutes == 0`.
      Its start/end are clamped into 09:00-19:00 with `end >= start`, so the response
      always contains a valid (empty) window, e.g. arriving at 18:30 -> 19:00-19:00.

    Args:
        start_date, end_date: Trip dates (inclusive), already validated by the request.
        arrival_time: "HH:mm" on the first day, or None if unknown.
        departure_time: "HH:mm" on the last day, or None if unknown.

    Returns:
        One `DayWindow` per trip day, in order.

    Example:
        Arrival 13:10 -> first day 14:15-19:00 (13:10 + 60 = 14:10, rounded up).
    """
    count = (end_date - start_date).days + 1
    windows: list[DayWindow] = []

    for index in range(count):
        number = index + 1
        start, end = DAY_START, DAY_END
        arrival = arrival_time if index == 0 else None
        departure = departure_time if index == count - 1 else None

        if arrival is not None:
            start = max(start, ceil_slot(parse_time(arrival) + ARRIVAL_BUFFER_MINUTES))

        if departure is not None:
            end = min(end, floor_slot(parse_time(departure) - DEPARTURE_BUFFER_MINUTES))

        warning = None

        if end - start < MIN_WINDOW_MINUTES:
            warning = _too_short_warning(number, arrival is not None, departure is not None)
            # Keep a valid (empty) window inside the default hours for the response.
            start = min(max(start, DAY_START), DAY_END)
            end = max(min(end, DAY_END), start)

        windows.append(
            DayWindow(
                day_number=number,
                date=start_date + timedelta(days=index),
                start=start,
                end=end,
                warning=warning,
            )
        )

    return windows


def _too_short_warning(number: int, after_arrival: bool, before_departure: bool) -> str:
    """User-facing warning for a day without enough time, naming the reason."""
    if after_arrival and before_departure:
        when = "between arrival and departure"
    elif after_arrival:
        when = "after arrival"
    else:
        when = "before departure"

    return f"Day {number}: less than an hour is left {when}, so no stops are planned."


# --- Scheduling --------------------------------------------------------------


class ScheduledStop(BaseModel):
    """One timed visit (a main stop or the lunch stop).

    `start` / `end` are minutes since midnight; they are 0 until `_fit` assigns them.
    """

    candidate: PlanCandidate  # The real place (Geoapify); full details are looked up in #42.
    reason: str  # The LLM's "why this fits you" sentence, shown as the description.
    is_meal_stop: bool  # True for lunch. Becomes `meal: "lunch"` in the response (#42).
    duration_minutes: int  # Visit length, rounded up to a slot.
    start: int = 0
    end: int = 0

    @property
    def start_time(self) -> str:
        return format_time(self.start)

    @property
    def end_time(self) -> str:
        return format_time(self.end)


class ScheduledLeg(BaseModel):
    """Travel between two consecutive stops.

    `source` is `straight_line` for our own estimates and `routing` once #41 replaces them
    with Geoapify Routing results.
    """

    from_place_id: str
    to_place_id: str
    # How this leg is travelled. Usually the traveler's choice, but short hops are walked
    # even on public transport or driving trips (see `geo.estimate_travel`).
    mode: Transport
    duration_minutes: int  # Exact estimate, not rounded to a slot.
    distance_meters: int
    source: LegSource
    # Route line as [longitude, latitude] points; only for routed legs.
    geometry: list[tuple[float, float]] | None = None


class DayPlan(BaseModel):
    """One day's stops in visiting order (lunch included), before times are assigned.

    `legs` are straight-line estimates; routing (#41) may replace them before `fit_day`.
    Stops are not trimmed yet, so routing sees every place the LLM picked.
    """

    day_number: int
    date: date
    theme: str  # LLM day title; "" if the LLM returned nothing for this day.
    window: DayWindow
    stops: list[ScheduledStop]  # In visiting order; `start`/`end` not set yet.
    legs: list[ScheduledLeg]  # Always len(stops) - 1, in order.
    warnings: list[str]  # E.g. the too-short window warning.


class ScheduledDay(BaseModel):
    """The final timeline for one day; maps 1:1 to the response `ItineraryDay` (#42)."""

    day_number: int
    date: date
    theme: str  # LLM day title; "" if the LLM returned nothing for this day.
    window: DayWindow
    stops: list[ScheduledStop]  # In visiting order, with times.
    legs: list[ScheduledLeg]  # Always len(stops) - 1, in order.
    warnings: list[str]  # Too-short window, dropped stops, routing fallback, ...

    @property
    def route_lines(self) -> list[list[tuple[float, float]]] | None:
        """One line per leg for the response `route_geometry`; None unless every leg was
        routed (no route is drawn from estimates).
        """
        if not self.legs or any(leg.geometry is None for leg in self.legs):
            return None

        return [leg.geometry for leg in self.legs if leg.geometry is not None]


def lunch_minutes(pace: Pace, budget: Budget) -> int:
    """How long to plan for lunch.

    A sit-down lunch takes a while, and we cannot know exactly how long: 90 minutes by
    default, 120 for travelers who want a slower day (`relaxed`) or a nicer meal (`premium`).
    """
    if pace == Pace.RELAXED or budget == Budget.PREMIUM:
        return LONG_LUNCH_MINUTES

    return LUNCH_MINUTES


def plan_trip(
    selection: ValidatedSelection,
    windows: list[DayWindow],
    transport: Transport,
    lunch_duration: int = LUNCH_MINUTES,
) -> list[DayPlan]:
    """Plan every day of the trip (order, lunch, estimated legs; no times yet).

    Days are matched by `day_number`. A window without a matching LLM day (the LLM skipped
    it) is still returned, as an empty day, so the response always has one entry per day.

    Args:
        selection: The validated LLM selection (#39).
        windows: Output of `day_windows`, one per trip day.
        transport: The traveler's transport choice, used for travel estimates.
        lunch_duration: Minutes for lunch, usually `lunch_minutes(pace, budget)`.

    Returns:
        One `DayPlan` per window, in order.
    """
    by_number = {day.day_number: day for day in selection.days}
    plans: list[DayPlan] = []

    for window in windows:
        day = by_number.get(window.day_number) or ValidatedDay(
            day_number=window.day_number, theme="", stops=[], lunch=None
        )
        plans.append(plan_day(day, window, transport, lunch_duration))

    return plans


def plan_day(
    day: ValidatedDay,
    window: DayWindow,
    transport: Transport,
    lunch_duration: int = LUNCH_MINUTES,
) -> DayPlan:
    """Order one day's selected places, add lunch, and estimate the legs between them.

    Steps:
    1. Too-short window: no stops, with the window's warning.
    2. Round each visit duration up to a slot, then order the stops by nearest neighbor
       starting at the LLM's first stop.
    3. Insert lunch (if the LLM chose one) after the first stop ending in 12:00-14:00
       (decided with estimated travel times).
    4. Estimate each leg from straight-line distance (`geo.estimate_travel`); short hops
       are walked even on public transport or driving trips.

    Nothing is dropped here: trimming to the window happens in `fit_day`.
    """
    if window.warning:
        return _plan(day, window, [], [], [window.warning])

    stops = _nearest_neighbor(
        [
            ScheduledStop(
                candidate=stop.candidate,
                reason=stop.reason,
                is_meal_stop=False,
                duration_minutes=ceil_slot(stop.duration_minutes),
            )
            for stop in day.stops
        ]
    )

    if day.lunch is not None:
        stops = _with_lunch(stops, day.lunch, window, transport, lunch_duration)

    legs = [_estimated_leg(a, b, transport) for a, b in zip(stops, stops[1:], strict=False)]

    return _plan(day, window, stops, legs, [])


def fit_day(
    plan: DayPlan, legs: list[ScheduledLeg] | None = None, warnings: list[str] | None = None
) -> ScheduledDay:
    """Assign times to a planned day and trim it to its window.

    The first stop starts at `window.start`; each next stop at the next 15-minute slot
    after the previous end + travel. The first stop that would end after `window.end` is
    dropped together with every stop after it, with a warning naming them.

    The result never contains a visit outside the window, and `legs` always has
    `len(stops) - 1` items.

    Args:
        plan: Output of `plan_day`.
        legs: Legs to time with, e.g. real routing legs (#41). Defaults to the plan's
            straight-line estimates.
        warnings: Extra day warnings to include (e.g. "routing unavailable").

    Raises:
        ValueError: If the number of legs does not match the stops (a programming error,
            not a user-facing one).
    """
    legs = plan.legs if legs is None else legs

    if len(legs) != max(len(plan.stops) - 1, 0):
        raise ValueError("Expected one leg between each pair of consecutive stops.")

    timed, kept_legs, fit_warnings = _fit(plan.day_number, plan.stops, legs, plan.window)

    return ScheduledDay(
        day_number=plan.day_number,
        date=plan.date,
        theme=plan.theme,
        window=plan.window,
        stops=timed,
        legs=kept_legs,
        warnings=[*plan.warnings, *(warnings or []), *fit_warnings],
    )


def schedule_trip(
    selection: ValidatedSelection,
    windows: list[DayWindow],
    transport: Transport,
    lunch_duration: int = LUNCH_MINUTES,
) -> list[ScheduledDay]:
    """Schedule every day with straight-line estimates only (no routing)."""
    return [fit_day(plan) for plan in plan_trip(selection, windows, transport, lunch_duration)]


def schedule_day(
    day: ValidatedDay,
    window: DayWindow,
    transport: Transport,
    lunch_duration: int = LUNCH_MINUTES,
) -> ScheduledDay:
    """Plan and fit one day with straight-line estimates only (no routing)."""
    return fit_day(plan_day(day, window, transport, lunch_duration))


def _nearest_neighbor(stops: list[ScheduledStop]) -> list[ScheduledStop]:
    """Order stops to avoid zig-zagging across the city.

    Starts at the LLM's first stop (there is no hotel in the MVP), then always goes to the
    closest stop not yet visited. Not globally optimal, and it does not need to be.
    On equal distances, the LLM's original order wins.
    """
    if not stops:
        return []

    ordered = [stops[0]]
    remaining = stops[1:]

    while remaining:
        here = ordered[-1].candidate
        # min() keeps the first (LLM order) on ties.
        closest = min(
            remaining,
            key=lambda stop: haversine_km(
                here.latitude, here.longitude, stop.candidate.latitude, stop.candidate.longitude
            ),
        )
        ordered.append(closest)
        remaining.remove(closest)

    return ordered


def _with_lunch(
    stops: list[ScheduledStop],
    lunch: PlanCandidate,
    window: DayWindow,
    transport: Transport,
    duration: int,
) -> list[ScheduledStop]:
    """Return `stops` with the lunch stop inserted, or unchanged if lunch does not fit.

    Lunch is only planned if the window covers 12:00-14:00 (so arrival days starting after
    noon and departure days ending before 14:00 get no lunch). It goes right after the
    first stop that ends in [12:00, 14:00), simulating the timeline with the same travel
    estimates and slot rounding as `_fit`. If no stop ends in that range (e.g. the day is
    done before noon, or a long visit runs from 11:00 to 14:30), there is no lunch.
    Skipping lunch is silent: it is an optional suggestion.
    """
    if window.start > LUNCH_FROM or window.end < LUNCH_UNTIL:
        return stops

    meal = ScheduledStop(
        candidate=lunch,
        reason="Lunch break near your stops.",
        is_meal_stop=True,
        duration_minutes=ceil_slot(duration),
    )
    legs = [_estimated_leg(a, b, transport) for a, b in zip(stops, stops[1:], strict=False)]
    end = window.start

    for index, stop in enumerate(stops):
        if index > 0:
            end = ceil_slot(end + legs[index - 1].duration_minutes)

        end += stop.duration_minutes

        if LUNCH_FROM <= end < LUNCH_UNTIL:
            return [*stops[: index + 1], meal, *stops[index + 1 :]]

        if end >= LUNCH_UNTIL:
            break

    return stops


def _fit(
    day_number: int, stops: list[ScheduledStop], legs: list[ScheduledLeg], window: DayWindow
) -> tuple[list[ScheduledStop], list[ScheduledLeg], list[str]]:
    """Assign start/end times and cut the day where it no longer fits the window.

    The first stop starts at `window.start`. Each next stop starts at the next slot after
    the previous end + travel time. The first stop that would end after `window.end` is
    dropped together with every stop after it (later stops cannot be reached without it
    in a sensible order). Because lunch is placed around noon, main stops in the afternoon
    are dropped before it; lunch only goes if it cannot fit itself.

    Used by `fit_day`, with estimated or real (routed) legs.

    Returns:
        `(timed_stops, kept_legs, warnings)`: the stops that fit, with times; the legs
        between them; and one warning naming the dropped main stops (if any). A dropped
        lunch is not named, as lunch is optional.
    """
    timed: list[ScheduledStop] = []
    current = window.start

    for index, stop in enumerate(stops):
        start = current if index == 0 else ceil_slot(current + legs[index - 1].duration_minutes)
        end = start + stop.duration_minutes

        if end > window.end:
            break

        timed.append(stop.model_copy(update={"start": start, "end": end}))
        current = end

    dropped = [stop.candidate.name for stop in stops[len(timed) :] if not stop.is_meal_stop]
    warnings = []

    if dropped:
        names = ", ".join(dropped)
        warnings.append(f"Day {day_number}: not enough time for {names}; left out of the plan.")

    return timed, legs[: max(len(timed) - 1, 0)], warnings


def _estimated_leg(a: ScheduledStop, b: ScheduledStop, transport: Transport) -> ScheduledLeg:
    """Straight-line travel estimate from stop `a` to stop `b` (`source: straight_line`).

    The leg's `mode` may be walking even if `transport` is not (short hops).
    """
    estimate = estimate_travel(
        a.candidate.latitude,
        a.candidate.longitude,
        b.candidate.latitude,
        b.candidate.longitude,
        transport,
    )

    return ScheduledLeg(
        from_place_id=a.candidate.place_id,
        to_place_id=b.candidate.place_id,
        mode=estimate.mode,
        duration_minutes=estimate.minutes,
        distance_meters=estimate.meters,
        source=LegSource.STRAIGHT_LINE,
    )


def _plan(
    day: ValidatedDay,
    window: DayWindow,
    stops: list[ScheduledStop],
    legs: list[ScheduledLeg],
    warnings: list[str],
) -> DayPlan:
    """Build a `DayPlan`; the date always comes from the window."""
    return DayPlan(
        day_number=day.day_number,
        date=window.date,
        theme=day.theme,
        window=window,
        stops=stops,
        legs=legs,
        warnings=warnings,
    )
