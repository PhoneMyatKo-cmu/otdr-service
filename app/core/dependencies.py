from fastapi import Depends,Request

from app.repositories.health_repository import HealthRepository
from app.services.health_service import HealthService


def get_health_repository() -> HealthRepository:
    return HealthRepository()


def get_health_service(
    repository: HealthRepository = Depends(get_health_repository),
) -> HealthService:
    return HealthService(repository=repository)

