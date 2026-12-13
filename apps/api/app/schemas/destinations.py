from pydantic import ConfigDict, Field

from app.schemas.common import Latitude, Longitude, ResponseModel
from app.schemas.examples import CITY_SEARCH_RESPONSE_EXAMPLE


class CitySearchResult(ResponseModel):
    id: str = Field(description="Geoapify place_id of the city; send back as `city_id`.")
    name: str
    region: str | None = None
    country: str
    latitude: Latitude
    longitude: Longitude


class CitySearchResponse(ResponseModel):
    model_config = ConfigDict(
        json_schema_serialization_defaults_required=True,
        json_schema_extra={"examples": [CITY_SEARCH_RESPONSE_EXAMPLE]},
    )

    results: list[CitySearchResult] = Field(max_length=5)
