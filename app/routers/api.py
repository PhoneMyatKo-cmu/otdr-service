from fastapi import APIRouter

from app.routers import device, health, measurements

api_router = APIRouter()
api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(device.router, prefix="/device", tags=["device"])
api_router.include_router(measurements.router, prefix="/measurements", tags=["measurements"])
