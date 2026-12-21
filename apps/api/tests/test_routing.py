import asyncio
from datetime import date
from typing import Any

import httpx

from app.schemas.common import Category, LegSource, Transport
from app.services.ai.base import PlanCandidate
from app.services.ai.validation import ValidatedDay, ValidatedStop
from app.services.geoapify import GeoapifyClient
from app.services.routing import ROUTING_PATH, route_day, route_trip
from app.services.schedule import DayPlan, DayWindow, ScheduledDay, day_windows, plan_day
from tests.conftest import FakeGeoapify

START = date(2030, 5, 1)
LAT, LON = 40.0, -3.0
KM_LAT = 1 / 111.2  # Degrees of latitude per kilometer (approx.).


def place(ref: str, km_north: float = 0.0) -> PlanCandidate:
    return PlanCandidate(
        ref=ref,
        place_id=f"id-{ref}",
        name=f"Place {ref}",
        category=Category.CULTURE,
        is_food_venue=False,
        latitude=LAT + km_north * KM_LAT,
        longitude=LON,
    )


def plan(
    stops: list[tuple[PlanCandidate, int]],
    transport: Transport = Transport.WALKING,
    start: str = "09:00",
    end: str = "19:00",
) -> DayPlan:
    day = ValidatedDay(
        day_number=1,
        theme="Theme",
        stops=[ValidatedStop(candidate=c, duration_minutes=m, reason="Fits.") for c, m in stops],
        lunch=None,
    )
    h1, m1 = map(int, start.split(":"))
    h2, m2 = map(int, end.split(":"))
    window = DayWindow(day_number=1, date=START, start=h1 * 60 + m1, end=h2 * 60 + m2)

    return plan_day(day, window, transport)


def routing_body(
    legs: list[tuple[float, float]], transit: list[bool] | None = None
) -> dict[str, Any]:
    """Geoapify GeoJSON routing response; `legs` = (meters, seconds) per leg."""
    transit = transit or [False] * len(legs)
    steps = [
        [{"instruction": {"type": "StartAt"}}]
        + ([{"instruction": {"type": "Transit"}}] if rides else [])
        + [{"instruction": {"type": "DestinationReached"}}]
        for rides in transit
    ]

    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "MultiLineString",
                    "coordinates": [
                        [[LON, LAT + i], [LON, LAT + i + 0.5]] for i in range(len(legs))
                    ],
                },
                "properties": {
                    "legs": [
                        {"distance": m, "time": s, "steps": st}
                        for (m, s), st in zip(legs, steps, strict=True)
                    ]
                },
            }
        ],
    }


def respond(*bodies: dict[str, Any] | httpx.Response) -> Any:
    """Handler answering successive routing calls with the given bodies/responses."""
    queue = list(bodies)

    def handler(_: httpx.Request) -> httpx.Response:
        body = queue.pop(0)

        return body if isinstance(body, httpx.Response) else httpx.Response(200, json=body)

    return handler


def route(client: GeoapifyClient, day_plan: DayPlan, transport: Transport) -> ScheduledDay:
    return asyncio.run(route_day(client, day_plan, transport))


def times(day: ScheduledDay) -> list[tuple[str, str, str]]:
    return [(s.candidate.ref, s.start_time, s.end_time) for s in day.stops]


FALLBACK_WARNING = "Day 1: travel times are rough estimates because routing was unavailable."


# --- Success ------------------------------------------------------------------------


def test_routed_legs_replace_estimates_and_set_times(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(routing_body([(1500.4, 1260), (800, 601)]))
    day_plan = plan([(place("a"), 60), (place("b", 1.0), 60), (place("c", 1.6), 60)])

    day = route(geoapify_client, day_plan, Transport.WALKING)

    # 21 min -> 10:21 -> 10:30; 601 s = 10.02 -> 11 min -> 11:41 -> 11:45.
    assert times(day) == [("a", "09:00", "10:00"), ("b", "10:30", "11:30"), ("c", "11:45", "12:45")]
    assert [(leg.duration_minutes, leg.distance_meters) for leg in day.legs] == [
        (21, 1500),
        (11, 800),
    ]
    assert all(leg.source == LegSource.ROUTING for leg in day.legs)
    assert all(leg.mode == Transport.WALKING for leg in day.legs)
    assert [(leg.from_place_id, leg.to_place_id) for leg in day.legs] == [
        ("id-a", "id-b"),
        ("id-b", "id-c"),
    ]
    assert day.route_lines == [[(LON, LAT), (LON, LAT + 0.5)], [(LON, LAT + 1), (LON, LAT + 1.5)]]
    assert day.warnings == []


def test_request_uses_all_stops_and_documented_parameters(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(routing_body([(100, 60), (100, 60)]))
    a, b, c = place("a"), place("b", 1.0), place("c", 2.0)

    route(geoapify_client, plan([(a, 60), (b, 60), (c, 60)]), Transport.WALKING)

    (request,) = fake_geoapify.requests
    assert request.url.path == ROUTING_PATH
    params = request.url.params
    assert params["waypoints"] == "|".join(f"{p.latitude},{p.longitude}" for p in (a, b, c))
    assert (params["mode"], params["format"], params["details"]) == (
        "walk",
        "geojson",
        "instruction_details",
    )


def test_routes_every_selected_stop_before_trimming(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    # The estimated 6 km walk (~2 h) would drop "far"; the real 20 min leg keeps it.
    fake_geoapify.handler = respond(routing_body([(7000, 1200)]))
    day_plan = plan([(place("a"), 120), (place("far", 6.0), 120)], end="14:00")

    day = route(geoapify_client, day_plan, Transport.WALKING)

    assert len(fake_geoapify.requests[0].url.params["waypoints"].split("|")) == 2
    assert times(day) == [("a", "09:00", "11:00"), ("far", "11:30", "13:30")]
    assert day.warnings == []


def test_overrun_after_routing_drops_trailing_stops(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(routing_body([(3000, 45 * 60)]))
    day_plan = plan([(place("a"), 120), (place("b", 0.2), 120)], end="13:00")

    day = route(geoapify_client, day_plan, Transport.WALKING)

    assert times(day) == [("a", "09:00", "11:00")]
    assert day.legs == []
    assert day.route_lines is None
    assert day.warnings == ["Day 1: not enough time for Place b; left out of the plan."]


# --- Modes ----------------------------------------------------------------------------


def test_public_transport_legs_without_a_ride_are_walking(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(routing_body([(900, 700), (5000, 1300)], [False, True]))
    day_plan = plan(
        [(place("a"), 60), (place("b", 0.7), 60), (place("c", 5.0), 60)],
        Transport.PUBLIC_TRANSPORT,
    )

    day = route(geoapify_client, day_plan, Transport.PUBLIC_TRANSPORT)

    (request,) = fake_geoapify.requests  # One call for the whole day.
    assert request.url.params["mode"] == "approximated_transit"
    assert [leg.mode for leg in day.legs] == [Transport.WALKING, Transport.PUBLIC_TRANSPORT]


def test_driving_day_walks_short_hops_with_separate_calls(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    # a -> b 0.3 km (walked), b -> c 5 km (driven), c -> d 0.3 km (walked).
    fake_geoapify.handler = lambda request: httpx.Response(200, json=routing_body([(400, 300)]))
    stops = [(place("a"), 60), (place("b", 0.3), 60), (place("c", 5.3), 60), (place("d", 5.6), 60)]
    day_plan = plan(stops, Transport.DRIVING)
    assert [leg.mode for leg in day_plan.legs] == [
        Transport.WALKING,
        Transport.DRIVING,
        Transport.WALKING,
    ]

    day = route(geoapify_client, day_plan, Transport.DRIVING)

    calls = [
        (r.url.params["mode"], len(r.url.params["waypoints"].split("|")))
        for r in fake_geoapify.requests
    ]
    assert sorted(calls) == [("drive", 2), ("walk", 2), ("walk", 2)]
    assert [leg.mode for leg in day.legs] == [
        Transport.WALKING,
        Transport.DRIVING,
        Transport.WALKING,
    ]
    assert [(leg.from_place_id, leg.to_place_id) for leg in day.legs] == [
        ("id-a", "id-b"),
        ("id-b", "id-c"),
        ("id-c", "id-d"),
    ]
    assert day.route_lines is not None and len(day.route_lines) == 3


def test_consecutive_driven_legs_share_one_call(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(routing_body([(5000, 600), (5000, 600)]))
    day_plan = plan(
        [(place("a"), 60), (place("b", 4.0), 60), (place("c", 8.0), 60)], Transport.DRIVING
    )

    route(geoapify_client, day_plan, Transport.DRIVING)

    (request,) = fake_geoapify.requests
    assert request.url.params["mode"] == "drive"
    assert len(request.url.params["waypoints"].split("|")) == 3


# --- No call ------------------------------------------------------------------------------


def test_days_with_zero_or_one_stop_make_no_call(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    for stops in ([], [(place("a"), 60)]):
        day = route(geoapify_client, plan(stops), Transport.WALKING)

        assert day.legs == []
        assert day.route_lines is None
        assert day.warnings == []

    assert fake_geoapify.requests == []


def test_too_short_day_makes_no_call_and_keeps_its_warning(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    (short,) = day_windows(START, START, arrival_time="18:30")
    day_plan = plan_day(
        ValidatedDay(day_number=1, theme="", stops=[], lunch=None), short, Transport.WALKING
    )

    day = route(geoapify_client, day_plan, Transport.WALKING)

    assert fake_geoapify.requests == []
    assert day.warnings == [short.warning]


# --- Fallback ---------------------------------------------------------------------------


def assert_fallback(day: ScheduledDay, stop_count: int) -> None:
    assert len(day.stops) == stop_count
    assert len(day.legs) == stop_count - 1
    assert all(leg.source == LegSource.STRAIGHT_LINE for leg in day.legs)
    assert day.route_lines is None
    assert day.warnings == [FALLBACK_WARNING]


def three_stops() -> DayPlan:
    return plan([(place("a"), 60), (place("b", 1.0), 60), (place("c", 2.0), 60)])


def test_no_path_found_falls_back_to_estimates(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    fake_geoapify.handler = respond(
        httpx.Response(400, json={"statusCode": 400, "message": "No path could be found for input"})
    )

    assert_fallback(route(geoapify_client, three_stops(), Transport.WALKING), 3)


def test_timeout_and_server_errors_fall_back_to_estimates(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    for handler in (
        timeout,
        respond(httpx.Response(500)),
        respond(httpx.Response(429)),
        respond(httpx.Response(200, text="not json")),
    ):
        fake_geoapify.handler = handler

        assert_fallback(route(geoapify_client, three_stops(), Transport.WALKING), 3)


def test_malformed_or_mismatched_responses_fall_back_to_estimates(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    wrong_count = routing_body([(100, 60)])  # One leg for two gaps.
    negative = routing_body([(100, -5), (100, 60)])
    bad_point = routing_body([(100, 60), (100, 60)])
    bad_point["features"][0]["geometry"]["coordinates"][0] = [["x"]]

    for body in ({"features": []}, {"type": "FeatureCollection"}, wrong_count, negative, bad_point):
        fake_geoapify.handler = respond(body)

        assert_fallback(route(geoapify_client, three_stops(), Transport.WALKING), 3)


def test_any_failed_run_falls_back_for_the_whole_day(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["mode"] == "drive":
            return httpx.Response(400, json={"message": "No path could be found for input"})

        return httpx.Response(200, json=routing_body([(400, 300)]))

    fake_geoapify.handler = handler
    stops = [(place("a"), 60), (place("b", 0.3), 60), (place("c", 5.3), 60)]

    day = route(geoapify_client, plan(stops, Transport.DRIVING), Transport.DRIVING)

    assert_fallback(day, 3)


# --- Whole trip -------------------------------------------------------------------------


def test_route_trip_routes_days_independently(
    fake_geoapify: FakeGeoapify, geoapify_client: GeoapifyClient
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # Day 2's first stop is further north; fail only that day.
        if request.url.params["waypoints"].startswith(f"{LAT + 10 * KM_LAT}"):
            return httpx.Response(503)

        return httpx.Response(200, json=routing_body([(500, 300)]))

    fake_geoapify.handler = handler
    plans = [
        plan([(place("a"), 60), (place("b", 0.5), 60)]),
        plan([(place("c", 10.0), 60), (place("d", 10.5), 60)]).model_copy(update={"day_number": 2}),
    ]

    days = asyncio.run(route_trip(geoapify_client, plans, Transport.WALKING))

    assert [d.day_number for d in days] == [1, 2]
    assert days[0].warnings == [] and days[0].route_lines is not None
    assert days[1].route_lines is None
    assert days[1].warnings == [
        "Day 2: travel times are rough estimates because routing was unavailable."
    ]
