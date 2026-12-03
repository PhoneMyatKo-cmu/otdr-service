



import dataclasses
from typing import Callable

from app.core.config import Settings, get_settings
from app.external.otdr_client import OtdrClient, OtdrClientError, OtdrDeviceBusyError, OtdrMeasurementRequest
from app.models.measurement import (
    ActiveMeasurementExistsError,
    MeasurementRecord,
    MeasurementStatus,
)
from app.repositories.measurement_repository import MeasurementRepository
from datetime import datetime, timedelta 
from app.utils.datetime import utc_now


class MeasurementServiceError(Exception):
    """Base error for measurement service operations."""


class InvalidPortError(MeasurementServiceError):
    """Raised when the requested port is outside the configured range."""


class DeviceBusyServiceError(MeasurementServiceError):
    """Raised when a measurement cannot start because another is already active."""

    def __init__(
        self,
        message: str = "A measurement is already in progress.",
        *,
        active_measurement_id: int | None = None,
    ) -> None:
        super().__init__(message)
        self.active_measurement_id = active_measurement_id


class MeasurementNotFoundError(MeasurementServiceError):
    """Raised when a measurement ID does not exist."""


class ResultNotReadyError(MeasurementServiceError):
    """Raised when a result is requested for a measurement that is not COMPLETED."""

    def __init__(
        self,
        message: str,
        *,
        status: MeasurementStatus,
    ) -> None:
        super().__init__(message)
        self.status = status


class DeviceCommunicationError(MeasurementServiceError):
    """Raised when communicating with the EXFO OTDR device fails."""


class MeasurementService:
    def __init__(self,
                 repository:MeasurementRepository,
                 client:OtdrClient,
                 settings:Settings | None =None,
                 clock:Callable[[], datetime] =utc_now):

        self._repository=repository
        self._client=client
        self._settings= settings or get_settings()
        self._clock=clock


    async def start_measurement(self, request:OtdrMeasurementRequest) -> MeasurementRecord:
        req=request or OtdrMeasurementRequest()
        if not 1<=req.port <= self._settings.otdr_max_ports:
            raise InvalidPortError()

        now = self._clock()    
        try:
            record=await self._repository.create_pending(port=req.port,
                                                     parameters=dataclasses.asdict(req),
                                                     created_at=now)
        except  ActiveMeasurementExistsError:
            active=await self._repository.get_active()
            raise DeviceBusyServiceError(active_measurement_id=active.id if active else None)

        try:
            device_measurement_id= await self._client.start_measurement(req)
        except OtdrDeviceBusyError as e:
            await self._repository.mark_rejected(
                measurement_id=record.id,
                finished_at=self._clock(),
                error_code="DEVICE_BUSY",
                error_message=str(e)
            )
    
            raise DeviceBusyServiceError(active_measurement_id=None,message=str(e))

        except OtdrClientError as e:
            await self._repository.mark_failed(
                measurement_id=record.id,
                finished_at=self._clock(),
                error_code="DEVICE_CONNECTION_FAILED",
                error_message=str(e),
                expected_status=MeasurementStatus.PENDING
            )
            raise DeviceCommunicationError()

        started_at=self._clock()
        deadline=started_at + timedelta(seconds=req.duration_s + self._settings.otdr_deadline_grace_s)
        running= await self._repository.mark_running(
            measurement_id=record.id,
            device_measurement_id=device_measurement_id,
            started_at=started_at,
            deadline=deadline
        )

        measurement_record=await self._repository.get_by_id(record.id)

        return measurement_record
  

  

        





    