import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.exceptions import AppError
from app.services.ai.base import PlanSelection
from app.services.ai.factory import create_planner_provider
from app.services.ai.fake import FakePlannerProvider
from app.services.ai.gemini import GeminiPlannerProvider
from app.services.trip_requests import PlaceType, TripRequests
from tests.test_ai_context import planning_context

TEST_GEMINI_KEY = "test-gemini-key"

SELECTION = {
    "days": [
        {
            "day_number": 1,
            "theme": "Old town",
            "stops": [{"ref": "p1", "duration_minutes": 60, "reason": "Fits culture."}],
            "lunch_ref": "p3",
        }
    ],
    "unmet_requests": ["No seaside places among the options."],
}


def gemini_text_response(text: str) -> httpx.Response:
    """Shape of a Gemini generateContent response (verified with the google-genai SDK)."""
    return httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
            ]
        },
    )


def gemini_error(code: int, status: str, message: str = "error") -> httpx.Response:
    return httpx.Response(
        code, json={"error": {"code": code, "message": message, "status": status}}
    )


def thinking_config(request: httpx.Request) -> dict[str, Any]:
    """The SDK sends snake_case keys here; Gemini accepts both spellings."""
    config = json.loads(request.content)["generationConfig"]["thinkingConfig"]

    return {key.replace("_", "").lower(): value for key, value in config.items()}


class FakeGemini:
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


def provider_with(
    handler: Callable[[httpx.Request], httpx.Response], model: str = "gemini-3.1-flash-lite"
) -> tuple[GeminiPlannerProvider, FakeGemini]:
    fake = FakeGemini(handler)
    settings = Settings(
        _env_file=None, gemini_api_key=SecretStr(TEST_GEMINI_KEY), gemini_model=model
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))

    return GeminiPlannerProvider(settings, http_client=http), fake


def select(provider: GeminiPlannerProvider | FakePlannerProvider) -> PlanSelection:
    return asyncio.run(provider.select_places(planning_context()))


# --- Gemini: success --------------------------------------------------------


def test_gemini_returns_parsed_selection() -> None:
    provider, _ = provider_with(lambda _: gemini_text_response(json.dumps(SELECTION)))

    selection = select(provider)

    assert selection == PlanSelection.model_validate(SELECTION)


def test_gemini_request_uses_structured_output_and_configured_model() -> None:
    provider, fake = provider_with(lambda _: gemini_text_response(json.dumps(SELECTION)))

    select(provider)

    [request] = fake.requests
    body = json.loads(request.content)
    config = body["generationConfig"]

    assert request.url.path.endswith("/models/gemini-3.1-flash-lite:generateContent")
    assert config["responseMimeType"] == "application/json"
    assert "responseSchema" in config or "responseJsonSchema" in config
    assert thinking_config(request) == {"thinkinglevel": "MINIMAL"}
    assert "Only use places from the CANDIDATES" in json.dumps(body["systemInstruction"])
    assert "p1" in json.dumps(body["contents"])


def test_gemini_2_models_disable_thinking_with_budget() -> None:
    provider, fake = provider_with(
        lambda _: gemini_text_response(json.dumps(SELECTION)), model="gemini-2.0-flash"
    )

    select(provider)

    assert thinking_config(fake.requests[0]) == {"thinkingbudget": 0}


def test_gemini_key_is_sent_in_header_not_url() -> None:
    provider, fake = provider_with(lambda _: gemini_text_response(json.dumps(SELECTION)))

    select(provider)

    request = fake.requests[0]
    assert request.headers["x-goog-api-key"] == TEST_GEMINI_KEY
    assert TEST_GEMINI_KEY not in str(request.url)
    assert TEST_GEMINI_KEY not in request.content.decode()


# --- Gemini: errors ---------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["not json", json.dumps({"days": [{"day_number": 1}]}), json.dumps({"x": 1}), ""]
)
def test_invalid_output_raises_llm_invalid_output(text: str) -> None:
    provider, _ = provider_with(lambda _: gemini_text_response(text))

    with pytest.raises(AppError) as exc_info:
        select(provider)

    assert exc_info.value.code == "llm_invalid_output"
    assert exc_info.value.status_code == 502


@pytest.mark.parametrize(
    ("response", "code", "status_code"),
    [
        (gemini_error(429, "RESOURCE_EXHAUSTED"), "upstream_unavailable", 503),
        (gemini_error(503, "UNAVAILABLE"), "upstream_unavailable", 503),
        (gemini_error(504, "DEADLINE_EXCEEDED"), "upstream_unavailable", 503),
        (gemini_error(500, "INTERNAL"), "upstream_error", 502),
        (gemini_error(404, "NOT_FOUND", "model no longer available"), "upstream_error", 502),
        (gemini_error(400, "INVALID_ARGUMENT", "API key not valid."), "configuration_error", 500),
        (gemini_error(403, "PERMISSION_DENIED"), "configuration_error", 500),
    ],
)
def test_api_errors_are_mapped(response: httpx.Response, code: str, status_code: int) -> None:
    provider, fake = provider_with(lambda _: response)

    with pytest.raises(AppError) as exc_info:
        select(provider)

    assert (exc_info.value.code, exc_info.value.status_code) == (code, status_code)
    assert len(fake.requests) == 1  # No SDK retries.


@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout, httpx.ConnectError])
def test_timeout_and_network_errors_are_unavailable(exc_type: type[httpx.HTTPError]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type("failed", request=request)

    provider, _ = provider_with(handler)

    with pytest.raises(AppError) as exc_info:
        select(provider)

    assert exc_info.value.code == "upstream_unavailable"


def test_missing_key_is_configuration_error_without_network_call() -> None:
    fake = FakeGemini(lambda _: gemini_text_response("{}"))
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    provider = GeminiPlannerProvider(Settings(_env_file=None), http_client=http)

    with pytest.raises(AppError) as exc_info:
        select(provider)

    assert exc_info.value.code == "configuration_error"
    assert "GEMINI_API_KEY" in exc_info.value.message
    assert fake.requests == []


@pytest.mark.parametrize(
    "response",
    [
        gemini_text_response(json.dumps(SELECTION)),
        gemini_error(429, "RESOURCE_EXHAUSTED"),
        gemini_error(400, "INVALID_ARGUMENT", "API key not valid."),
        gemini_text_response("not json"),
    ],
)
def test_key_never_in_logs(response: httpx.Response, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    provider, _ = provider_with(lambda _: response)

    with contextlib.suppress(AppError):
        select(provider)

    assert TEST_GEMINI_KEY not in caplog.text


# --- Fake provider and factory ----------------------------------------------


def test_fake_provider_fills_days_from_candidates_without_network() -> None:
    selection = select(FakePlannerProvider())

    assert [d.day_number for d in selection.days] == [1, 2, 3]
    assert [s.ref for s in selection.days[0].stops] == ["p1", "p2"]  # Non-food only.
    assert selection.days[0].lunch_ref == "p3"
    assert selection.days[1].stops == []  # Candidates used up; never repeats a place.


def test_factory_selects_provider_from_config() -> None:
    gemini = create_planner_provider(Settings(_env_file=None))
    fake = create_planner_provider(Settings(_env_file=None, ai_provider="fake"))

    assert (gemini.name, gemini.model) == ("gemini", "gemini-3.1-flash-lite")
    assert (fake.name, fake.model) == ("fake", "fake-planner")


def test_fake_provider_needs_no_gemini_key() -> None:
    settings = Settings(_env_file=None, ai_provider="fake")

    assert "GEMINI_API_KEY" not in settings.missing_api_keys()


def test_unmet_requests_default_to_empty_when_missing() -> None:
    answer = {"days": SELECTION["days"]}
    provider, _ = provider_with(lambda _: gemini_text_response(json.dumps(answer)))

    assert select(provider).unmet_requests == []


# --- Request extraction (#61) -------------------------------------------------


def test_gemini_extracts_requests_with_structured_output() -> None:
    answer = {"place_names": ["Prado Museum", " prado museum "], "place_types": ["beach"]}
    provider, fake = provider_with(lambda _: gemini_text_response(json.dumps(answer)))

    requests = asyncio.run(provider.extract_requests("Prado and the sea please", "Madrid"))

    assert requests == TripRequests(place_names=["Prado Museum"], place_types=[PlaceType.BEACH])

    body = json.loads(fake.requests[0].content)

    assert "place_types" in json.dumps(body["generationConfig"])
    assert "Prado and the sea please" in json.dumps(body["contents"])


def test_gemini_extraction_invalid_output_is_llm_invalid_output() -> None:
    answer = {"place_types": ["castle"]}  # not an allowed place type
    provider, _ = provider_with(lambda _: gemini_text_response(json.dumps(answer)))

    with pytest.raises(AppError) as exc_info:
        asyncio.run(provider.extract_requests("castles", "Madrid"))

    assert exc_info.value.code == "llm_invalid_output"


def test_fake_provider_extracts_place_types_by_keyword() -> None:
    requests = asyncio.run(
        FakePlannerProvider().extract_requests("Seaside and the Prado please", "Madrid")
    )

    assert requests == TripRequests(place_types=[PlaceType.BEACH])
