"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends, Request

from app.services.ai.base import AIPlannerProvider
from app.services.geoapify import GeoapifyClient


def get_geoapify_client(request: Request) -> GeoapifyClient:
    return request.app.state.geoapify


GeoapifyDep = Annotated[GeoapifyClient, Depends(get_geoapify_client)]


def get_planner(request: Request) -> AIPlannerProvider:
    return request.app.state.planner


PlannerDep = Annotated[AIPlannerProvider, Depends(get_planner)]
