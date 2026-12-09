from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.external.otdr_client import OtdrMeasurementRequest
from app.models.measurement import (
    MeasurementRecord,
    MeasurementStatus,
    ResultSummary,
)


class MeasurementCreateRequest(BaseModel):
    port: int = Field(default=1, ge=1, le=64)
    serial_number: str | None = None
    auto_settings: bool = False
    duration_s: float = Field(default=15.0, gt=0)
    pulse_ns: float = Field(default=3.0, gt=0)
    wavelength_nm: float = Field(default=1650.0, gt=0)
    splice_loss_threshold: float = 0.02
    reflectance_threshold: float = -75.0
    end_of_fiber_threshold: float = 4.0
    external_ref: dict[str, Any] | None = None

    def to_client_request(self) -> OtdrMeasurementRequest:
        return OtdrMeasurementRequest(
            port=self.port,
            serial_number=self.serial_number,
            auto_settings=self.auto_settings,
            duration_s=self.duration_s,
            pulse_ns=self.pulse_ns,
            wavelength_nm=self.wavelength_nm,
            splice_loss_threshold=self.splice_loss_threshold,
            reflectance_threshold=self.reflectance_threshold,
            end_of_fiber_threshold=self.end_of_fiber_threshold,
        )


class MeasurementErrorInfo(BaseModel):
    code: str | None = None
    message: str | None = None


class ResultSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    length_m: float | None = None
    loss_db: float | None = None
    global_verdict: str | None = None
    analysis_status: str | None = None
    has_fault: bool | None = None
    has_error: bool | None = None
    wavelength_nm: float | None = None
    pulse_ns: float | None = None
    range_m: float | None = None
    injection_level_db: float | None = None
    live_fiber_power: str | None = None
    event_count: int | None = None


class MeasurementResponse(BaseModel):
    id: int
    device_measurement_id: str | None = None
    port: int
    status: MeasurementStatus
    device_status: str | None = None
    progress: float
    parameters: dict[str, Any]
    external_ref: dict[str, Any] | None = None
    created_at: datetime
    started_at: datetime | None = None
    deadline: datetime | None = None
    finished_at: datetime | None = None
    error: MeasurementErrorInfo | None = None
    summary: ResultSummaryResponse | None = None

    @classmethod
    def from_record(
        cls,
        record: MeasurementRecord,
        summary: ResultSummary | None = None,
    ) -> "MeasurementResponse":
        error = (
            MeasurementErrorInfo(code=record.error_code, message=record.error_message)
            if record.error_code or record.error_message
            else None
        )
        return cls(
            id=record.id,
            device_measurement_id=record.device_measurement_id,
            port=record.port,
            status=record.status,
            device_status=record.device_status,
            progress=record.progress,
            parameters=record.parameters,
            external_ref=record.external_ref,
            created_at=record.created_at,
            started_at=record.started_at,
            deadline=record.deadline,
            finished_at=record.finished_at,
            error=error,
            summary=(
                ResultSummaryResponse.model_validate(summary)
                if summary is not None
                else None
            ),
        )


class MeasurementListResponse(BaseModel):
    items: list[MeasurementResponse]
    total: int
    limit: int
    offset: int


class DeviceStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    busy: bool
    active_measurement_id: int | None = None
    status: MeasurementStatus | None = None
    progress: float | None = None


class ApiErrorResponse(BaseModel):
    code: str
    message: str
    active_measurement_id: int | None = None
