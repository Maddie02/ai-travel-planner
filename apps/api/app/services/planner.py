from app.schemas.examples import GENERATE_RESPONSE_EXAMPLE
from app.schemas.itinerary import GenerateTripRequest, GenerateTripResponse


def generate_trip(request: GenerateTripRequest) -> GenerateTripResponse:
    """STUB (#35): validates the request (done by the schema) and returns the static contract
    example. The real generation flow is implemented in #42.
    """
    del request  # Not used by the stub.
    return GenerateTripResponse.model_validate(GENERATE_RESPONSE_EXAMPLE)
