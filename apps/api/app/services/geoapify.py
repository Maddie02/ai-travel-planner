"""Small async client for the Geoapify REST API.

Geoapify requires the API key as a query parameter, so request URLs contain the key. This
module therefore never logs URLs or raw httpx exceptions, and silences httpx's own request
logging.
"""

import asyncio
import logging
from typing import Any

import httpx
from fastapi import status

from app.core.config import Settings
from app.core.exceptions import AppError

logger = logging.getLogger(__name__)

# httpx logs "HTTP Request: GET <full url>" at INFO level, which would include the API key.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

GEOAPIFY_BASE_URL = "https://api.geoapify.com"

# The free plan allows ~5 requests/second; a trip makes several parallel Places calls.
MAX_CONCURRENT_REQUESTS = 4


class GeoapifyBadRequestError(AppError):
    """Geoapify answered HTTP 400 (e.g. an invalid place ID).

    Defaults to `502 upstream_error`; callers can catch it when a 400 has a specific meaning,
    e.g. an unknown `city_id` -> `404 city_not_found`.
    """

    def __init__(self) -> None:
        super().__init__(
            "The places service returned an error.",
            code="upstream_error",
            status_code=status.HTTP_502_BAD_GATEWAY,
        )


class GeoapifyClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self._http = http
        self._settings = settings
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

    async def get(
        self, path: str, params: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        """GET a Geoapify endpoint and return the JSON body.

        `timeout` overrides the configured timeout (seconds) for this call.

        Errors are mapped to the API error contract:
        - missing or rejected key -> 500 configuration_error
        - timeout, network error, rate/quota limit -> 503 upstream_unavailable
        - HTTP 400 -> GeoapifyBadRequestError (502 upstream_error unless the caller handles it)
        - any other provider error or invalid response -> 502 upstream_error
        """
        api_key = self._settings.require_geoapify_key()

        try:
            async with self._slots:
                response = await self._http.get(
                    f"{GEOAPIFY_BASE_URL}{path}",
                    params={**params, "apiKey": api_key},
                    timeout=timeout or self._settings.geoapify_timeout_seconds,
                )
        except httpx.TimeoutException:
            logger.warning("Geoapify %s timed out", path)
            raise _unavailable() from None
        except httpx.TransportError as exc:
            logger.warning("Geoapify %s network error: %s", path, type(exc).__name__)
            raise _unavailable() from None

        if response.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN):
            logger.error("Geoapify rejected the API key (HTTP %s)", response.status_code)

            raise AppError(
                "GEOAPIFY_API_KEY was rejected by Geoapify. Check the key.",
                code="configuration_error",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if response.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            logger.warning("Geoapify rate or quota limit reached")
            raise _unavailable()

        if response.status_code == status.HTTP_400_BAD_REQUEST:
            logger.warning("Geoapify %s rejected the request (HTTP 400)", path)
            raise GeoapifyBadRequestError()

        if response.status_code >= 400:
            logger.warning("Geoapify %s returned HTTP %s", path, response.status_code)
            raise _upstream_error()

        try:
            body = response.json()
        except ValueError:
            logger.warning("Geoapify %s returned invalid JSON", path)
            raise _upstream_error() from None

        if not isinstance(body, dict):
            raise _upstream_error()

        return body


def _unavailable() -> AppError:
    return AppError(
        "The places service is temporarily unavailable. Please try again shortly.",
        code="upstream_unavailable",
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _upstream_error() -> AppError:
    return AppError(
        "The places service returned an error.",
        code="upstream_error",
        status_code=status.HTTP_502_BAD_GATEWAY,
    )
