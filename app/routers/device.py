from fastapi import APIRouter, Depends

from app.core.dependencies import get_measurement_service
from app.schemas.measurement import DeviceStatusResponse
from app.services.otdr_services import MeasurementService

router = APIRouter()


@router.get("/status", response_model=DeviceStatusResponse)
async def get_device_status(
    service: MeasurementService = Depends(get_measurement_service),
) -> DeviceStatusResponse:
    status = await service.get_device_status()
    return DeviceStatusResponse.model_validate(status)
