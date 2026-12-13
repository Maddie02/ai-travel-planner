from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_dev_routes_available_locally(client: TestClient) -> None:
    assert client.get("/dev/places").status_code == 200


def test_dev_routes_disabled_outside_local() -> None:
    settings = Settings(_env_file=None, environment="production")

    with TestClient(create_app(settings)) as client:
        assert client.get("/dev/places").status_code == 404
        assert client.get("/dev/candidates", params={"city_id": "x"}).status_code == 404


def test_dev_routes_not_in_openapi(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert not any(path.startswith("/dev") for path in paths)
