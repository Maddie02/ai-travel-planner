import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.services.ai.factory import create_planner_provider
from app.services.geoapify import GeoapifyClient

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        # One shared HTTP client for the app's lifetime (connection reuse).
        async with httpx.AsyncClient() as http:
            app.state.geoapify = GeoapifyClient(http, settings)
            app.state.planner = create_planner_provider(settings)
            yield

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    register_exception_handlers(app)
    app.include_router(api_router)

    if settings.environment == "local":
        # Developer test pages (e.g. /dev/places). Never exposed in other environments.
        from app.dev.routes import router as dev_router

        app.include_router(dev_router)

    missing = settings.missing_api_keys()

    if missing:
        logger.warning(
            "Missing API keys: %s. Endpoints that need them will return a configuration error.",
            ", ".join(missing),
        )

    return app


app = create_app()
