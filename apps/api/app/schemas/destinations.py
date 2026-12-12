from pydantic import Field

from app.schemas.common import Latitude, Longitude, ResponseModel


class CitySearchResult(ResponseModel):
    id: str = Field(description="Geoapify place_id of the city; send back as `city_id`.")
    name: str
    region: str | None = None
    country: str
    latitude: Latitude
    longitude: Longitude


class CitySearchResponse(ResponseModel):
    results: list[CitySearchResult] = Field(max_length=5)
