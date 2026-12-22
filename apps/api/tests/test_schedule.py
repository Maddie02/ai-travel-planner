from datetime import date, timedelta

import pytest

from app.schemas.common import Budget, Category, LegSource, MealType, Pace, Transport
from app.services.ai.base import PlanCandidate
from app.services.ai.validation import ValidatedDay, ValidatedSelection, ValidatedStop
from app.services.geo import estimate_travel, haversine_km
from app.services.schedule import (
    LONG_LUNCH_MINUTES,
    LUNCH_MINUTES,
    DayWindow,
    ScheduledLeg,
    day_windows,
    fit_day,
    lunch_minutes,
    parse_time,
    plan_day,
    plan_trip,
    schedule_day,
    schedule_trip,
)

START = date(2030, 5, 1)  # Pure functions: no "today" check involved.
LAT, LON = 40.0, -3.0
KM_LAT = 1 / 111.2  # Degrees of latitude per kilometer (approx.).


def place(ref: str, km_north: float = 0.0, *, food: bool = False) -> PlanCandidate:
    return PlanCandidate(
        ref=ref,
        place_id=f"id-{ref}",
        name=f"Place {ref}",
        category=Category.OTHER if food else Category.CULTURE,
        is_food_venue=food,
        latitude=LAT + km_north * KM_LAT,
        longitude=LON,
    )


def vday(
    stops: list[tuple[PlanCandidate, int]], lunch: PlanCandidate | None = None, number: int = 1
) -> ValidatedDay:
    return ValidatedDay(
        day_number=number,
        theme=f"Theme {number}",
        stops=[ValidatedStop(candidate=c, duration_minutes=m, reason="Fits.") for c, m in stops],
        lunch=lunch,
    )


def window(start: str = "09:00", end: str = "19:00") -> DayWindow:
    return DayWindow(day_number=1, date=START, start=parse_time(start), end=parse_time(end))


def times(day_stops: list) -> list[tuple[str, str, str]]:
    return [(s.candidate.ref, s.start_time, s.end_time) for s in day_stops]


# --- Day windows ---------------------------------------------------------------


def spans(windows: list[DayWindow]) -> list[tuple[str, str]]:
    return [(w.start_time, w.end_time) for w in windows]


def test_full_days_use_default_window() -> None:
    windows = day_windows(START, START + timedelta(days=2))

    assert spans(windows) == [("09:00", "19:00")] * 3
    assert [w.date for w in windows] == [START + timedelta(days=i) for i in range(3)]
    assert [w.minutes for w in windows] == [600] * 3
    assert all(w.warning is None for w in windows)


def test_arrival_only_limits_first_day_and_rounds_up_to_quarter_hour() -> None:
    windows = day_windows(START, START + timedelta(days=1), arrival_time="13:10")

    assert spans(windows) == [("14:15", "19:00"), ("09:00", "19:00")]


def test_departure_only_limits_last_day_and_rounds_down_to_quarter_hour() -> None:
    windows = day_windows(START, START + timedelta(days=1), departure_time="16:10")

    assert spans(windows) == [("09:00", "19:00"), ("09:00", "14:30")]


def test_one_day_trip_applies_both_buffers() -> None:
    (only,) = day_windows(START, START, arrival_time="09:00", departure_time="18:00")

    assert (only.start_time, only.end_time, only.minutes) == ("10:00", "16:30", 390)


def test_early_arrival_and_late_departure_are_clipped_to_default_window() -> None:
    windows = day_windows(
        START, START + timedelta(days=1), arrival_time="06:00", departure_time="22:30"
    )

    assert spans(windows) == [("09:00", "19:00"), ("09:00", "19:00")]


@pytest.mark.parametrize(
    ("arrival", "departure", "span", "when"),
    [
        ("18:30", None, ("19:00", "19:00"), "after arrival"),
        ("23:30", None, ("19:00", "19:00"), "after arrival"),
        ("17:45", None, ("18:45", "19:00"), "after arrival"),  # 15 minutes left.
        (None, "08:00", ("09:00", "09:00"), "before departure"),
        (None, "11:00", ("09:00", "09:30"), "before departure"),  # 30 minutes left.
        ("10:00", "12:00", ("11:00", "11:00"), "between arrival and departure"),
    ],
)
def test_too_short_window_has_no_planning_time_and_a_warning(
    arrival: str | None, departure: str | None, span: tuple[str, str], when: str
) -> None:
    (only,) = day_windows(START, START, arrival_time=arrival, departure_time=departure)

    assert (only.start_time, only.end_time) == span
    assert only.minutes == 0
    assert only.warning is not None
    assert when in only.warning


def test_exactly_one_hour_window_is_allowed() -> None:
    (only,) = day_windows(START, START, arrival_time="17:00")

    assert (only.start_time, only.end_time, only.minutes, only.warning) == (
        "18:00",
        "19:00",
        60,
        None,
    )


# --- Travel estimates ------------------------------------------------------------


@pytest.mark.parametrize(
    ("km_apart", "transport", "expected"),
    [
        # 1 km apart -> 1.3 km: walk 20 min; transit 15 + 6 = 21 (walk wins); car 10 + 4 = 14.
        (1.0, Transport.WALKING, (20, Transport.WALKING)),
        (1.0, Transport.PUBLIC_TRANSPORT, (20, Transport.WALKING)),
        (1.0, Transport.DRIVING, (14, Transport.DRIVING)),
        # 4 km apart -> 5.2 km: walk 78 min; transit 15 + 21 = 36; car 10 + 13 = 23.
        (4.0, Transport.WALKING, (78, Transport.WALKING)),
        (4.0, Transport.PUBLIC_TRANSPORT, (36, Transport.PUBLIC_TRANSPORT)),
        (4.0, Transport.DRIVING, (23, Transport.DRIVING)),
        # 0.5 km apart -> 0.65 km: walk 10 min beats car 10 + 2 = 12.
        (0.5, Transport.DRIVING, (10, Transport.WALKING)),
    ],
)
def test_travel_estimate_takes_faster_of_walking_and_chosen_transport(
    km_apart: float, transport: Transport, expected: tuple[int, Transport]
) -> None:
    a, b = place("a"), place("b", km_north=km_apart)
    km = haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)

    estimate = estimate_travel(a.latitude, a.longitude, b.latitude, b.longitude, transport)

    assert km == pytest.approx(km_apart, rel=0.01)
    assert estimate.meters == round(km * 1.3 * 1000)
    assert (estimate.minutes, estimate.mode) == expected


def test_travel_estimate_for_same_place_is_zero_walking() -> None:
    estimate = estimate_travel(LAT, LON, LAT, LON, Transport.PUBLIC_TRANSPORT)

    assert estimate == (0, 0, Transport.WALKING)


def test_legs_on_public_transport_trip_walk_short_hops_and_ride_long_ones() -> None:
    a, near, far = place("a"), place("near", km_north=1.0), place("far", km_north=5.0)

    day = schedule_day(vday([(a, 60), (near, 60), (far, 60)]), window(), Transport.PUBLIC_TRANSPORT)

    assert [(leg.mode, leg.duration_minutes) for leg in day.legs] == [
        (Transport.WALKING, 20),
        (Transport.PUBLIC_TRANSPORT, 36),
    ]
    assert times(day.stops) == [
        ("a", "09:00", "10:00"),
        ("near", "10:30", "11:30"),
        ("far", "12:15", "13:15"),
    ]


# --- Scheduling --------------------------------------------------------------------


def test_full_day_assigns_times_on_quarter_hours_with_straight_line_legs() -> None:
    a, b = place("a"), place("b", km_north=1.0)

    day = schedule_day(vday([(a, 60), (b, 50)]), window(), Transport.WALKING)

    # 1.3 km walk = 20 min -> next quarter hour; 50 min visit rounds up to 60.
    assert times(day.stops) == [("a", "09:00", "10:00"), ("b", "10:30", "11:30")]
    assert [s.duration_minutes for s in day.stops] == [60, 60]
    assert len(day.legs) == 1
    assert day.legs[0].source == LegSource.STRAIGHT_LINE
    assert (day.legs[0].from_place_id, day.legs[0].to_place_id) == ("id-a", "id-b")
    assert day.legs[0].duration_minutes == 20
    assert day.warnings == []
    assert (day.theme, day.date, day.window.start_time) == ("Theme 1", START, "09:00")


def test_nearest_neighbor_starts_at_first_llm_stop() -> None:
    first, far, near = place("a"), place("far", km_north=5.0), place("near", km_north=1.0)

    day = schedule_day(vday([(first, 30), (far, 30), (near, 30)]), window(), Transport.DRIVING)

    assert [s.candidate.ref for s in day.stops] == ["a", "near", "far"]


def test_arrival_day_starts_at_window_start() -> None:
    (first_window,) = day_windows(START, START, arrival_time="14:00")

    day = schedule_day(vday([(place("a"), 60), (place("b"), 60)]), first_window, Transport.WALKING)

    assert times(day.stops) == [("a", "15:00", "16:00"), ("b", "16:00", "17:00")]


def test_departure_day_ends_before_window_end() -> None:
    (last_window,) = day_windows(START, START, departure_time="13:00")
    stops = [(place("a"), 120), (place("b"), 60)]

    day = schedule_day(vday(stops), last_window, Transport.WALKING)

    assert last_window.end_time == "11:30"
    assert times(day.stops) == [("a", "09:00", "11:00")]
    assert "Place b" in day.warnings[0]


def test_one_day_trip_with_arrival_and_departure() -> None:
    (only,) = day_windows(START, START, arrival_time="09:30", departure_time="17:00")
    stops = [(place("a"), 90), (place("b"), 90), (place("c"), 90), (place("d"), 90)]

    day = schedule_day(vday(stops), only, Transport.WALKING)

    assert (only.start_time, only.end_time) == ("10:30", "15:30")
    assert times(day.stops) == [
        ("a", "10:30", "12:00"),
        ("b", "12:00", "13:30"),
        ("c", "13:30", "15:00"),
    ]
    assert day.warnings == ["Day 1: not enough time for Place d; left out of the plan."]


def test_too_short_window_returns_no_stops_and_its_warning() -> None:
    (short,) = day_windows(START, START, arrival_time="18:30")

    day = schedule_day(
        vday([(place("a"), 60)], lunch=place("l", food=True)), short, Transport.WALKING
    )

    assert day.stops == []
    assert day.legs == []
    assert day.warnings == [short.warning]


def test_lunch_is_inserted_after_first_stop_ending_after_noon() -> None:
    stops = [(place("a"), 120), (place("b"), 120), (place("c"), 60)]

    day = schedule_day(vday(stops, lunch=place("l", food=True)), window(), Transport.WALKING)

    assert times(day.stops) == [
        ("a", "09:00", "11:00"),
        ("b", "11:00", "13:00"),
        ("l", "13:00", "14:30"),
        ("c", "14:30", "15:30"),
    ]
    assert [s.meal for s in day.stops] == [None, None, MealType.LUNCH, None]
    assert len(day.legs) == 3


def test_lunch_can_be_the_last_stop() -> None:
    stops = [(place("a"), 180)]

    day = schedule_day(vday(stops, lunch=place("l", food=True)), window("10:00"), Transport.WALKING)

    assert times(day.stops) == [("a", "10:00", "13:00"), ("l", "13:00", "14:30")]


def test_lunch_uses_given_duration() -> None:
    stops = [(place("a"), 180)]

    day = schedule_day(
        vday(stops, lunch=place("l", food=True)), window(), Transport.WALKING, LONG_LUNCH_MINUTES
    )

    assert times(day.stops)[-1] == ("l", "12:00", "14:00")


@pytest.mark.parametrize(
    ("stops", "span"),
    [
        ([(place("a"), 60)], ("12:15", "19:00")),  # Arrival day starting after noon.
        ([(place("a"), 60)], ("09:00", "13:45")),  # Departure day ending before 14:00.
        ([(place("a"), 60), (place("b"), 60)], ("09:00", "19:00")),  # Done before noon.
        ([(place("a"), 120), (place("b"), 180)], ("09:00", "19:00")),  # 11:00, then 14:00.
    ],
)
def test_lunch_is_skipped_when_no_stop_ends_at_lunch_time(
    stops: list[tuple[PlanCandidate, int]], span: tuple[str, str]
) -> None:
    day = schedule_day(vday(stops, lunch=place("l", food=True)), window(*span), Transport.WALKING)

    assert all(s.meal is None for s in day.stops)
    assert len(day.stops) == len(stops)
    assert day.warnings == []


def test_overflowing_stops_are_dropped_with_names_and_lunch_is_kept() -> None:
    stops = [(place(r), 180) for r in "abcd"]

    day = schedule_day(vday(stops, lunch=place("l", food=True)), window(), Transport.WALKING)

    assert times(day.stops) == [
        ("a", "09:00", "12:00"),
        ("l", "12:00", "13:30"),
        ("b", "13:30", "16:30"),
    ]
    assert len(day.legs) == 2
    assert day.warnings == ["Day 1: not enough time for Place c, Place d; left out of the plan."]


def test_far_stop_drops_it_and_all_following() -> None:
    # Nearest neighbor visits the 10 km stop last; it no longer fits after the walk.
    stops = [(place("a"), 180), (place("b"), 180), (place("far", km_north=10.0), 60)]

    day = schedule_day(vday(stops), window("09:00", "17:00"), Transport.WALKING)

    assert [s.candidate.ref for s in day.stops] == ["a", "b"]
    assert "Place far" in day.warnings[0]


@pytest.mark.parametrize("transport", list(Transport))
@pytest.mark.parametrize(("arrival", "departure"), [(None, None), ("11:20", None), (None, "15:40")])
def test_no_visit_ends_after_window_end(
    transport: Transport, arrival: str | None, departure: str | None
) -> None:
    (only,) = day_windows(START, START, arrival_time=arrival, departure_time=departure)
    stops = [(place(f"p{i}", km_north=i * 1.7), 30 + 25 * i) for i in range(6)]

    day = schedule_day(vday(stops, lunch=place("l", 0.5, food=True)), only, transport)

    assert day.stops
    assert all(only.start <= s.start < s.end <= only.end for s in day.stops)
    assert all(a.end <= b.start for a, b in zip(day.stops, day.stops[1:], strict=False))
    assert len(day.legs) == len(day.stops) - 1


def test_lunch_duration_depends_on_pace_and_budget() -> None:
    assert lunch_minutes(Pace.BALANCED, Budget.MID_RANGE) == LUNCH_MINUTES == 90
    assert lunch_minutes(Pace.PACKED, Budget.BUDGET) == LUNCH_MINUTES
    assert lunch_minutes(Pace.RELAXED, Budget.MID_RANGE) == LONG_LUNCH_MINUTES == 120
    assert lunch_minutes(Pace.BALANCED, Budget.PREMIUM) == LONG_LUNCH_MINUTES


def test_schedule_trip_pairs_windows_with_days_and_fills_missing_days() -> None:
    windows = day_windows(START, START + timedelta(days=1), arrival_time="18:30")
    selection = ValidatedSelection(days=[vday([(place("a"), 60)], number=2)], warnings=[])

    days = schedule_trip(selection, windows, Transport.WALKING)

    assert [d.day_number for d in days] == [1, 2]
    assert days[0].stops == []
    assert days[0].warnings == [windows[0].warning]
    assert times(days[1].stops) == [("a", "09:00", "10:00")]


# --- Plan, then fit with given legs ---------------------------------------------------


def routed(minutes: int, geometry: bool = True) -> ScheduledLeg:
    return ScheduledLeg(
        from_place_id="x",
        to_place_id="y",
        mode=Transport.WALKING,
        duration_minutes=minutes,
        distance_meters=minutes * 75,
        source=LegSource.ROUTING,
        geometry=[(LON, LAT), (LON, LAT + 0.001)] if geometry else None,
    )


def test_plan_keeps_every_stop_untimed_with_estimated_legs() -> None:
    stops = [(place(r), 180) for r in "abcd"]  # Far more than fits into one day.

    plan = plan_day(vday(stops, lunch=place("l", food=True)), window(), Transport.WALKING)

    assert [s.candidate.ref for s in plan.stops] == ["a", "l", "b", "c", "d"]
    assert all(s.start == s.end == 0 for s in plan.stops)
    assert len(plan.legs) == 4
    assert all(leg.source == LegSource.STRAIGHT_LINE for leg in plan.legs)
    assert plan.warnings == []


def test_plan_for_too_short_window_is_empty_with_warning() -> None:
    (short,) = day_windows(START, START, arrival_time="18:30")

    plan = plan_day(vday([(place("a"), 60)]), short, Transport.WALKING)

    assert (plan.stops, plan.legs, plan.warnings) == ([], [], [short.warning])


def test_fit_uses_given_legs_and_keeps_order_and_lunch() -> None:
    stops = [(place("a"), 120), (place("b"), 60), (place("c"), 60)]
    plan = plan_day(vday(stops, lunch=place("l", food=True)), window(), Transport.WALKING)

    day = fit_day(plan, [routed(10), routed(20), routed(5)])

    assert times(day.stops) == [
        ("a", "09:00", "11:00"),
        ("b", "11:15", "12:15"),
        ("l", "12:45", "14:15"),
        ("c", "14:30", "15:30"),
    ]
    assert [leg.source for leg in day.legs] == [LegSource.ROUTING] * 3
    assert day.warnings == []


def test_fit_with_faster_real_legs_keeps_stops_estimates_would_drop() -> None:
    # Estimated walk 6 km x 1.3 at 4 km/h ~ 2 h; the real (e.g. transit) leg takes 25 min.
    stops = [(place("a"), 120), (place("far", km_north=6.0), 120)]
    plan = plan_day(vday(stops), window("09:00", "14:00"), Transport.WALKING)

    estimated = fit_day(plan)
    real = fit_day(plan, [routed(25)])

    assert [s.candidate.ref for s in estimated.stops] == ["a"]
    assert times(real.stops) == [("a", "09:00", "11:00"), ("far", "11:30", "13:30")]
    assert real.warnings == []


def test_fit_drops_trailing_stops_that_overrun_with_real_legs() -> None:
    stops = [(place("a"), 120), (place("b"), 120)]
    plan = plan_day(vday(stops), window("09:00", "13:00"), Transport.WALKING)
    assert len(fit_day(plan).stops) == 2

    day = fit_day(plan, [routed(25)], warnings=["Routing note."])

    assert times(day.stops) == [("a", "09:00", "11:00")]
    assert day.legs == []
    assert day.warnings == [
        "Routing note.",
        "Day 1: not enough time for Place b; left out of the plan.",
    ]


def test_fit_requires_one_leg_per_gap() -> None:
    plan = plan_day(vday([(place("a"), 60), (place("b"), 60)]), window(), Transport.WALKING)

    with pytest.raises(ValueError, match="one leg"):
        fit_day(plan, [])


def test_route_lines_only_when_every_leg_was_routed() -> None:
    plan = plan_day(vday([(place("a"), 60), (place("b"), 60)]), window(), Transport.WALKING)

    assert fit_day(plan).route_lines is None  # Estimated legs have no geometry.
    assert fit_day(plan, [routed(10, geometry=False)]).route_lines is None
    assert fit_day(plan, [routed(10)]).route_lines == [[(LON, LAT), (LON, LAT + 0.001)]]


def test_plan_trip_matches_schedule_trip_without_routing() -> None:
    windows = day_windows(START, START + timedelta(days=1))
    selection = ValidatedSelection(
        days=[vday([(place("a"), 60), (place("b", 1.0), 60)], number=1)], warnings=[]
    )

    plans = plan_trip(selection, windows, Transport.WALKING)

    assert [fit_day(p) for p in plans] == schedule_trip(selection, windows, Transport.WALKING)
