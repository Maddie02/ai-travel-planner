"""Gemini implementation of AIPlannerProvider (google-genai SDK, structured JSON output)."""

import logging

import httpx
from fastapi import status
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.services.ai.base import AIPlannerProvider, PlanningContext, PlanSelection
from app.services.ai.prompt import (
    EXTRACTION_INSTRUCTION,
    SYSTEM_INSTRUCTION,
    build_extraction_prompt,
    build_prompt,
)
from app.services.trip_requests import TripRequests

logger = logging.getLogger(__name__)


class GeminiPlannerProvider(AIPlannerProvider):
    name = "gemini"

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self.model = settings.gemini_model
        self._http_client = http_client  # Tests inject a mock transport here.
        self._client: genai.Client | None = None

    async def extract_requests(self, special_requests: str, city_name: str) -> TripRequests:
        requests = await self._generate(
            EXTRACTION_INSTRUCTION,
            build_extraction_prompt(special_requests, city_name),
            TripRequests,
            temperature=0.0,
        )

        return requests.cleaned()

    async def select_places(self, context: PlanningContext) -> PlanSelection:
        return await self._generate(
            SYSTEM_INSTRUCTION, build_prompt(context), PlanSelection, temperature=0.4
        )

    async def _generate[Output: BaseModel](
        self, instruction: str, prompt: str, schema: type[Output], temperature: float
    ) -> Output:
        """One structured-output call; the answer is parsed into `schema`."""
        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=instruction,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=temperature,
            thinking_config=_thinking_off(self.model),
        )

        try:
            response = await client.aio.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )
        except errors.APIError as exc:
            raise _map_api_error(exc) from None
        except httpx.TimeoutException:
            logger.warning("Gemini request timed out")
            raise _unavailable() from None
        except httpx.TransportError as exc:
            logger.warning("Gemini network error: %s", type(exc).__name__)
            raise _unavailable() from None

        return _parse(response, schema)

    def _get_client(self) -> genai.Client:
        # Created on first use so the app starts (and tests run) without a key.
        if self._client is None:
            self._client = genai.Client(
                api_key=self._settings.require_gemini_key(),
                http_options=types.HttpOptions(
                    timeout=int(self._settings.gemini_timeout_seconds * 1000),  # milliseconds
                    retry_options=types.HttpRetryOptions(attempts=1),  # no SDK retries
                    httpx_async_client=self._http_client,
                ),
            )

        return self._client


def _thinking_off(model: str) -> types.ThinkingConfig:
    """Minimal thinking for speed and free-tier quota; the API differs per model generation."""
    if model.startswith("gemini-2."):
        return types.ThinkingConfig(thinking_budget=0)

    return types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)


def _parse[Output: BaseModel](
    response: types.GenerateContentResponse, schema: type[Output]
) -> Output:
    if isinstance(response.parsed, schema):
        return response.parsed

    try:
        return schema.model_validate_json(response.text or "")
    except ValidationError:
        logger.warning("Gemini returned output that does not match the %s schema", schema.__name__)

        raise AppError(
            "The AI returned an invalid itinerary.",
            code="llm_invalid_output",
            status_code=status.HTTP_502_BAD_GATEWAY,
        ) from None


def _map_api_error(exc: errors.APIError) -> AppError:
    code = exc.code
    message = (exc.message or "").lower()
    logger.warning("Gemini API error: HTTP %s %s", code, exc.status)

    # Gemini answers 400 INVALID_ARGUMENT "API key not valid" for a bad key.
    if code in (401, 403) or (code == 400 and "api key" in message):
        return AppError(
            "GEMINI_API_KEY was rejected by Gemini. Check the key.",
            code="configuration_error",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if code in (429, 503, 504):
        return _unavailable()

    return AppError(
        "The AI service returned an error.",
        code="upstream_error",
        status_code=status.HTTP_502_BAD_GATEWAY,
    )


def _unavailable() -> AppError:
    return AppError(
        "The AI service is busy or unavailable. Please try again shortly.",
        code="upstream_unavailable",
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )
