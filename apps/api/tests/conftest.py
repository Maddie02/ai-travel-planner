from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

ALLOWED_ORIGIN = "http://localhost:3000"


@pytest.fixture
def test_settings() -> Settings:
    # Ignore the developer's local .env so tests are reproducible and never use real keys.
    return Settings(_env_file=None, cors_origins=[ALLOWED_ORIGIN])


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(test_settings)) as test_client:
        yield test_client
