"""Contract examples. Must stay identical to the JSON in docs/AI_PLANNING_ARCHITECTURE.md
(enforced by tests/test_contract_docs.py). Used for OpenAPI examples and the generate stub endpoint.

All IDs, coordinates, and times are illustrative only.
"""

from typing import Any

CITY_SEARCH_RESPONSE_EXAMPLE: dict[str, Any] = {
    "results": [
        {
            "id": "example-city-id",
            "name": "Lisbon",
            "region": "Lisbon",
            "country": "Portugal",
            "latitude": 38.7077,
            "longitude": -9.1365,
        }
    ]
}

GENERATE_REQUEST_EXAMPLE: dict[str, Any] = {
    "city_id": "example-city-id",
    "start_date": "2027-04-15",
    "end_date": "2027-04-17",
    "arrival_time": "13:00",
    "departure_time": None,
    "traveler_type": "couple",
    "adult_count": 2,
    "children_ages": [],
    "interests": ["culture", "food", "history"],
    "pace": "balanced",
    "budget": "mid_range",
    "transport": "walking",
    "special_requests": "Local places and quieter neighborhoods",
}

GENERATE_RESPONSE_EXAMPLE: dict[str, Any] = {
    "destination": {
        "id": "example-city-id",
        "name": "Lisbon",
        "country": "Portugal",
        "latitude": 38.7077,
        "longitude": -9.1365,
    },
    "start_date": "2027-04-15",
    "end_date": "2027-04-17",
    "days": [
        {
            "day_number": 1,
            "date": "2027-04-15",
            "window_start": "14:00",
            "window_end": "19:00",
            "theme": "Historic Lisbon",
            "visits": [
                {
                    "order": 1,
                    "place_id": "example-poi-id-1",
                    "name": "Example Museum",
                    "category": "culture",
                    "is_meal_stop": False,
                    "latitude": 38.71,
                    "longitude": -9.13,
                    "address": "Example Street 1, Lisbon",
                    "start_time": "14:00",
                    "end_time": "15:00",
                    "duration_minutes": 60,
                    "description": "Matches your interest in culture and history.",
                    "opening_hours": "Tu-Su 10:00-18:00",
                    "website": None,
                },
                {
                    "order": 2,
                    "place_id": "example-poi-id-2",
                    "name": "Example Viewpoint",
                    "category": "history",
                    "is_meal_stop": False,
                    "latitude": 38.712,
                    "longitude": -9.131,
                    "address": None,
                    "start_time": "15:12",
                    "end_time": "16:12",
                    "duration_minutes": 60,
                    "description": "A quieter spot with views over the old town.",
                    "opening_hours": None,
                    "website": None,
                },
            ],
            "travel_legs": [
                {
                    "from_place_id": "example-poi-id-1",
                    "to_place_id": "example-poi-id-2",
                    "mode": "walking",
                    "source": "routing",
                    "duration_minutes": 12,
                    "distance_meters": 850,
                }
            ],
            "route_geometry": {
                "type": "MultiLineString",
                "coordinates": [[[-9.13, 38.71], [-9.131, 38.712]]],
            },
            "warnings": [],
        }
    ],
    "warnings": ["Opening hours come from community map data and are not verified."],
    "meta": {"llm_provider": "gemini", "llm_model": "example-model-name"},
}
