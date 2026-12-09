



import dataclasses
from datetime import datetime, timedelta
import json
import logging
from typing import Any, Callable, Protocol

from app.core.config import Settings, get_settings
from app.external.otdr_client import (
    OtdrClient,
    OtdrClientError,
    OtdrDeviceBusyError,
    OtdrMeasurementRequest,
    OtdrNotFoundError,
)
from app.models.measurement import (
    ActiveMeasurementExistsError,
    MeasurementRecord,
    MeasurementStatus,
    ResultSummary,
)
from app.repositories.measurement_repository import MeasurementRepository
from app.utils.datetime import (
    parse_device_timestamp,
    parse_iso_duration_seconds,
    utc_now,
)

logger = logging.getLogger(__name__)


class ResultPublisher(Protocol):
    async def publish_result(
        self,
        measurement_id: str,
        result: dict[str, Any],
    ) -> None: ...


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


@dataclasses.dataclass(slots=True)
class DeviceStatus:
    busy: bool
    active_measurement_id: int | None = None
    status: MeasurementStatus | None = None
    progress: float | None = None


class MeasurementService:
    def __init__(self,
                 repository:MeasurementRepository,
                 client:OtdrClient,
                 settings:Settings | None =None,
                 clock:Callable[[], datetime] =utc_now,
                 *,
                 result_publisher: ResultPublisher):

        self._repository=repository
        self._client=client
        self._settings= settings or get_settings()
        self._clock=clock
        self._result_publisher = result_publisher


    async def start_measurement(self, request:OtdrMeasurementRequest, external_ref = None) -> MeasurementRecord:
        req=request or OtdrMeasurementRequest()
        if not 1<=req.port <= self._settings.otdr_max_ports:
            raise InvalidPortError()

        now = self._clock()    
        try:
            record=await self._repository.create_pending(port=req.port,
                                                     parameters=dataclasses.asdict(req),
                                                     created_at=now,external_ref=external_ref)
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

    async def tick(self) -> None:
        m = await self._repository.get_active()
        if m is None:
            return
        if m.status == MeasurementStatus.PENDING:
            await self._handle_pending(m)
        elif m.status == MeasurementStatus.RUNNING:
            await self._poll_running(m)
        elif m.status == MeasurementStatus.FETCHING_RESULT:
            await self._fetch_results(m)

    async def _handle_pending(self, m: MeasurementRecord) -> None:
        now = self._clock()
        age_s = (now - m.created_at).total_seconds()
        if age_s > self._settings.otdr_pending_timeout_s:
            logger.warning(
                "Marking stale PENDING measurement %d as FAILED (age=%.1fs)",
                m.id,
                age_s,
            )
            await self._repository.mark_failed(
                m.id,
                expected_status=MeasurementStatus.PENDING,
                finished_at=now,
                error_code="STALE_PENDING",
                error_message=f"Pending measurement timed out after {age_s:.1f}s",
            )

    async def _poll_running(self, m: MeasurementRecord) -> None:
        if not m.device_measurement_id:
            await self._repository.mark_failed(
                m.id,
                expected_status=MeasurementStatus.RUNNING,
                finished_at=self._clock(),
                error_code="MISSING_DEVICE_ID",
                error_message="Running measurement is missing device_measurement_id",
            )
            return

        payload: dict | None = None
        try:
            payload = await self._client.get_measurement(m.device_measurement_id)
        except OtdrNotFoundError as e:
            logger.warning("Measurement %d vanished from device: %s", m.id, e)
            await self._repository.mark_failed(
                m.id,
                expected_status=MeasurementStatus.RUNNING,
                finished_at=self._clock(),
                error_code="LOST_ON_DEVICE",
                error_message=str(e),
            )
            return
        except OtdrClientError as e:
            logger.warning("Polling device failed for measurement %d: %s", m.id, e)

        if payload is not None:
            device_status = str(payload.get("status") or "")
            result_id = payload.get("resultId")

            if device_status == "Completed" and result_id:
                await self._repository.mark_fetching_result(
                    m.id,
                    device_result_id=str(result_id),
                    device_status=device_status,
                )
                return

            if device_status == "InProgress":
                elapsed_s = parse_iso_duration_seconds(payload.get("duration"))
                requested_s = float(m.parameters.get("duration_s") or 0)
                if elapsed_s is not None and requested_s > 0:
                    progress = min(0.95, max(0.0, elapsed_s / requested_s))
                else:
                    progress = m.progress

                await self._repository.update_running_progress(
                    m.id,
                    device_status=device_status,
                    progress=progress,
                    started_at=parse_device_timestamp(payload.get("startTime")),
                )
            else:
                if device_status != (m.device_status or ""):
                    logger.warning(
                        "Measurement %d reported unknown device status %r",
                        m.id,
                        device_status,
                    )
                await self._repository.update_running_progress(
                    m.id,
                    device_status=device_status,
                    progress=m.progress,
                )

        now = self._clock()
        if m.deadline is not None and now >= m.deadline:
            logger.warning("Measurement %d exceeded deadline (%s)", m.id, m.deadline)
            await self._repository.mark_timed_out(
                m.id,
                finished_at=now,
                error_message="Measurement exceeded deadline",
            )

    async def _fetch_results(self, m: MeasurementRecord) -> None:
        if not m.device_result_id:
            await self._repository.mark_failed(
                m.id,
                expected_status=MeasurementStatus.FETCHING_RESULT,
                finished_at=self._clock(),
                error_code="MISSING_RESULT_ID",
                error_message="Measurement in FETCHING_RESULT is missing device_result_id",
            )
            return

        try:
            cidm = await self._client.get_result_cidm(m.device_result_id)
            sor = await self._client.get_result_sor(m.device_result_id)
        except OtdrClientError as e:
            attempts = await self._repository.increment_fetch_attempts(m.id)
            logger.warning(
                "Result fetch attempt %s failed for measurement %d: %s",
                attempts,
                m.id,
                e,
            )
            if (
                attempts is not None
                and attempts >= self._settings.otdr_result_fetch_max_attempts
            ):
                await self._repository.mark_failed(
                    m.id,
                    expected_status=MeasurementStatus.FETCHING_RESULT,
                    finished_at=self._clock(),
                    error_code="RESULT_FETCH_FAILED",
                    error_message=str(e),
                )
            return

        await self._repository.complete_with_result(
            m.id,
            finished_at=self._clock(),
            cidm_json=json.dumps(cidm),
            sor_blob=sor,
            summary=ResultSummary(),
        )
        await self._result_publisher.publish_result(str(m.id), cidm)
        logger.info("Published CIDM result for measurement %d to MQTT", m.id)

    async def get_device_status(self) -> DeviceStatus:
        active = await self._repository.get_active()
        if active is None:
            return DeviceStatus(busy=False)
        return DeviceStatus(
            busy=True,
            active_measurement_id=active.id,
            status=active.status,
            progress=active.progress,
        )

    async def get_measurement(
        self,
        measurement_id: int,
    ) -> tuple[MeasurementRecord, ResultSummary | None]:
        record = await self._repository.get_by_id(measurement_id)
        if record is None:
            raise MeasurementNotFoundError(f"Measurement {measurement_id} not found")
        summary = (
            await self._repository.get_result_summary(measurement_id)
            if record.status == MeasurementStatus.COMPLETED
            else None
        )
        return record, summary

    async def list_measurements(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        status: MeasurementStatus | None = None,
        port: int | None = None,
    ) -> tuple[list[tuple[MeasurementRecord, ResultSummary | None]], int]:
        return await self._repository.list_measurements(
            limit=limit,
            offset=offset,
            status=status,
            port=port,
        )

    async def _require_completed(self, measurement_id: int) -> MeasurementRecord:
        record = await self._repository.get_by_id(measurement_id)
        if record is None:
            raise MeasurementNotFoundError(f"Measurement {measurement_id} not found")
        if record.status != MeasurementStatus.COMPLETED:
            raise ResultNotReadyError(
                f"Measurement {measurement_id} is {record.status.value}, result not available",
                status=record.status,
            )
        return record

    async def get_result_cidm(self, measurement_id: int) -> dict[str, Any]:
        await self._require_completed(measurement_id)
        raw = await self._repository.get_result_cidm(measurement_id)
        if raw is None:
            raise MeasurementNotFoundError(
                f"CIDM result for measurement {measurement_id} not found"
            )
        return json.loads(raw)

    async def get_result_sor(self, measurement_id: int) -> bytes:
        await self._require_completed(measurement_id)
        blob = await self._repository.get_result_sor(measurement_id)
        if blob is None:
            raise MeasurementNotFoundError(
                f"SOR result for measurement {measurement_id} not found"
            )
        return blob
  

  

        





    