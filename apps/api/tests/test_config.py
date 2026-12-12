import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.core.exceptions import AppError
from tests.conftest import ALLOWED_ORIGIN


def test_preflight_from_allowed_origin_is_accepted(client: TestClient) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_request_from_allowed_origin_gets_cors_header(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": ALLOWED_ORIGIN})

    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_request_from_unknown_origin_gets_no_cors_header(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers


def test_cors_origins_parsed_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, https://demo.example/ ,")

    settings = Settings(_env_file=None)

    assert settings.cors_origins == ["http://localhost:3000", "https://demo.example"]


def test_api_keys_are_optional_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEOAPIFY_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "")

    settings = Settings(_env_file=None)

    assert settings.missing_api_keys() == ["GEOAPIFY_API_KEY", "GEMINI_API_KEY"]


def test_require_missing_key_raises_clear_configuration_error() -> None:
    settings = Settings(_env_file=None, geoapify_api_key=None)

    with pytest.raises(AppError) as exc_info:
        settings.require_geoapify_key()

    assert exc_info.value.code == "configuration_error"
    assert exc_info.value.status_code == 500
    assert "GEOAPIFY_API_KEY" in exc_info.value.message


def test_require_present_key_returns_value() -> None:
    settings = Settings(_env_file=None, gemini_api_key=SecretStr("test-key"))

    assert settings.require_gemini_key() == "test-key"


def test_api_keys_are_not_exposed_in_repr_or_dump() -> None:
    settings = Settings(
        _env_file=None,
        geoapify_api_key=SecretStr("geo-secret"),
        gemini_api_key=SecretStr("gemini-secret"),
    )

    assert "geo-secret" not in repr(settings)
    assert "gemini-secret" not in str(settings.model_dump())
