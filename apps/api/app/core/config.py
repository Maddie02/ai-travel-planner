from functools import lru_cache
from typing import Annotated, Literal

from fastapi import status
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.exceptions import AppError


class Settings(BaseSettings):
    """Application settings loaded from environment variables and `.env`.

    API keys are optional at startup so the app, tests, and CI run without them.
    Features that need a key call the matching `require_*` method, which fails
    with a clear error if the key is missing.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Travel Planner API"
    app_version: str = "0.1.0"
    environment: str = "local"
    debug: bool = False

    # Comma-separated list in the environment, e.g. "http://localhost:3000,https://example.com".
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    geoapify_api_key: SecretStr | None = None
    geoapify_timeout_seconds: float = 10.0

    # "gemini" (default) or "fake" (deterministic, no key needed; for local UI work and tests).
    ai_provider: Literal["gemini", "fake"] = "gemini"

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_timeout_seconds: float = 30.0

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("geoapify_api_key", "gemini_api_key", mode="before")
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def missing_api_keys(self) -> list[str]:
        missing = []
        if self.geoapify_api_key is None:
            missing.append("GEOAPIFY_API_KEY")
        if self.ai_provider == "gemini" and self.gemini_api_key is None:
            missing.append("GEMINI_API_KEY")
        return missing

    def require_geoapify_key(self) -> str:
        return _require(self.geoapify_api_key, "GEOAPIFY_API_KEY")

    def require_gemini_key(self) -> str:
        return _require(self.gemini_api_key, "GEMINI_API_KEY")


def _require(key: SecretStr | None, env_name: str) -> str:
    if key is None:
        raise AppError(
            f"{env_name} is not configured on the server.",
            code="configuration_error",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    return key.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()
