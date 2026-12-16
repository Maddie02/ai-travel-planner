import pytest

from app.services.trip_requests import (
    MAX_REQUESTED_NAMES,
    MAX_REQUESTED_TYPES,
    PlaceType,
    TripRequests,
    keyword_place_types,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We want to go to the seaside at least once.", [PlaceType.BEACH]),
        ("A nice park and a local market, please", [PlaceType.PARK, PlaceType.MARKET]),
        ("Somewhere with a great view", [PlaceType.VIEWPOINT]),
        ("Quiet places, kid-friendly", []),
        ("Museum of the Sea", [PlaceType.BEACH, PlaceType.MUSEUM]),
        ("Prague parking", []),  # whole words only
    ],
)
def test_keyword_place_types(text: str, expected: list[PlaceType]) -> None:
    assert keyword_place_types(text) == expected


def test_cleaned_strips_deduplicates_and_caps() -> None:
    requests = TripRequests(
        place_names=[" Prado Museum ", "prado museum", "", *[f"Place {i}" for i in range(10)]],
        place_types=[PlaceType.BEACH, PlaceType.BEACH, *PlaceType],
    ).cleaned()

    assert requests.place_names[0] == "Prado Museum"
    assert len(requests.place_names) == MAX_REQUESTED_NAMES
    assert requests.place_types[0] == PlaceType.BEACH
    assert len(requests.place_types) == MAX_REQUESTED_TYPES
    assert len(set(requests.place_types)) == len(requests.place_types)


def test_is_empty() -> None:
    assert TripRequests().is_empty
    assert not TripRequests(place_types=[PlaceType.PARK]).is_empty
