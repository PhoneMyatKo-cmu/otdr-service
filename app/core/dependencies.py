from fastapi import Depends, Request

from app.repositories.health_repository import HealthRepository
from app.services.health_service import HealthService
from app.services.otdr_services import MeasurementService


def get_health_repository() -> HealthRepository:
    return HealthRepository()


def get_health_service(
    repository: HealthRepository = Depends(get_health_repository),
) -> HealthService:
    return HealthService(repository=repository)


def get_measurement_service(request: Request) -> MeasurementService:
    return request.app.state.measurement_service
