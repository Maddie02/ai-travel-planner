from fastapi import APIRouter

from app.api.routes import destinations, health, itineraries

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(destinations.router)
api_router.include_router(itineraries.router)
