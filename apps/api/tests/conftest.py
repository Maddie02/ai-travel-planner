from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.deps import get_geoapify_client
from app.core.config import Settings
from app.main import create_app
from app.services.geoapify import GeoapifyClient

ALLOWED_ORIGIN = "http://localhost:3000"
TEST_GEOAPIFY_KEY = "test-geoapify-key"


@pytest.fixture
def test_settings() -> Settings:
    # Ignore the developer's local .env so tests are reproducible and never use real keys.
    return Settings(_env_file=None, cors_origins=[ALLOWED_ORIGIN])


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


Handler = Callable[[httpx.Request], httpx.Response]


class FakeGeoapify:
    """Stands in for the Geoapify API. Set `handler` to control responses; inspect `requests`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler: Handler = lambda _: httpx.Response(200, json={"results": []})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


@pytest.fixture
def geoapify(app: FastAPI, test_settings: Settings) -> Iterator[FakeGeoapify]:
    """Route all Geoapify calls to a fake; no real network calls are made."""
    fake = FakeGeoapify()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    settings = test_settings.model_copy(update={"geoapify_api_key": SecretStr(TEST_GEOAPIFY_KEY)})
    app.dependency_overrides[get_geoapify_client] = lambda: GeoapifyClient(http, settings)
    yield fake
    app.dependency_overrides.pop(get_geoapify_client, None)
