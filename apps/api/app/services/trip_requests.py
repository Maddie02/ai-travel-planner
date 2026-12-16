"""What the traveler explicitly asked for in `special_requests` (#61).

The LLM extracts named places and place types from the free text; the places service then looks
them up in Geoapify so the planner can actually include them.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field

MAX_REQUESTED_NAMES = 5
MAX_REQUESTED_TYPES = 3


class PlaceType(StrEnum):
    """Kinds of places a traveler can ask for in free text."""

    BEACH = "beach"
    PARK = "park"
    MARKET = "market"
    VIEWPOINT = "viewpoint"
    MUSEUM = "museum"


# Geoapify categories per requested place type (all verified against the Places API).
PLACE_TYPE_CATEGORIES: dict[PlaceType, tuple[str, ...]] = {
    PlaceType.BEACH: ("beach",),
    PlaceType.PARK: ("leisure.park",),
    PlaceType.MARKET: ("commercial.marketplace",),
    PlaceType.VIEWPOINT: ("tourism.attraction.viewpoint",),
    PlaceType.MUSEUM: ("entertainment.museum",),
}

# Simple English keywords, used by the fake provider (no LLM) as a fallback.
PLACE_TYPE_KEYWORDS: dict[PlaceType, tuple[str, ...]] = {
    PlaceType.BEACH: ("beach", "seaside", "sea", "coast", "swim"),
    PlaceType.PARK: ("park", "garden", "green"),
    PlaceType.MARKET: ("market",),
    PlaceType.VIEWPOINT: ("viewpoint", "view", "panorama", "lookout"),
    PlaceType.MUSEUM: ("museum",),
}


class TripRequests(BaseModel):
    place_names: list[str] = Field(
        default_factory=list,
        description=(
            "Specific places the traveler wants to visit, as their common English name "
            "(e.g. 'Prado Museum', 'Royal Palace'). Empty if none."
        ),
    )
    place_types: list[PlaceType] = Field(
        default_factory=list,
        description="Kinds of places the traveler explicitly asks for. Empty if none.",
    )

    def cleaned(self) -> "TripRequests":
        """Strip, deduplicate, and cap the lists (never trust LLM output sizes)."""
        names: list[str] = []

        for name in self.place_names:
            name = name.strip()

            if name and name.casefold() not in {n.casefold() for n in names}:
                names.append(name)

        types = list(dict.fromkeys(self.place_types))

        return TripRequests(
            place_names=names[:MAX_REQUESTED_NAMES],
            place_types=types[:MAX_REQUESTED_TYPES],
        )

    @property
    def is_empty(self) -> bool:
        return not self.place_names and not self.place_types


def keyword_place_types(text: str) -> list[PlaceType]:
    """Place types mentioned in `text`, by whole-word keyword match."""
    words = set(re.findall(r"[a-z]+", text.casefold()))

    return [
        place_type for place_type, keywords in PLACE_TYPE_KEYWORDS.items() if words & set(keywords)
    ]
