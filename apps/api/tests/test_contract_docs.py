"""Keeps the JSON examples in docs/AI_PLANNING_ARCHITECTURE.md and the code in sync."""

import json
import re
from pathlib import Path

import pytest

from app.schemas.destinations import CitySearchResponse
from app.schemas.examples import (
    CITY_SEARCH_RESPONSE_EXAMPLE,
    GENERATE_REQUEST_EXAMPLE,
    GENERATE_RESPONSE_EXAMPLE,
)
from app.schemas.itinerary import GenerateTripResponse

DOC = Path(__file__).resolve().parents[3] / "docs" / "AI_PLANNING_ARCHITECTURE.md"


def json_block_after(heading: str) -> object:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(rf"^### {re.escape(heading)}\n.*?```json\n(.*?)\n```", text, re.S | re.M)
    assert match, f"No JSON block found under '### {heading}' in {DOC.name}"
    return json.loads(match.group(1))


@pytest.mark.parametrize(
    ("heading", "example"),
    [
        ("City Search", CITY_SEARCH_RESPONSE_EXAMPLE),
        ("Generate Request", GENERATE_REQUEST_EXAMPLE),
        ("Generate Response", GENERATE_RESPONSE_EXAMPLE),
    ],
)
def test_docs_examples_match_code(heading: str, example: object) -> None:
    assert json_block_after(heading) == example


def test_response_examples_are_valid_and_round_trip() -> None:
    city = CitySearchResponse.model_validate(CITY_SEARCH_RESPONSE_EXAMPLE)
    trip = GenerateTripResponse.model_validate(GENERATE_RESPONSE_EXAMPLE)

    assert city.model_dump(mode="json") == CITY_SEARCH_RESPONSE_EXAMPLE
    assert trip.model_dump(mode="json") == GENERATE_RESPONSE_EXAMPLE
