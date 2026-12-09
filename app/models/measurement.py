from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class MeasurementStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    FETCHING_RESULT = "FETCHING_RESULT"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


ACTIVE_STATUSES: frozenset[MeasurementStatus] = frozenset(
    {
        MeasurementStatus.PENDING,
        MeasurementStatus.RUNNING,
        MeasurementStatus.FETCHING_RESULT,
    }
)

TERMINAL_STATUSES: frozenset[MeasurementStatus] = frozenset(
    {
        MeasurementStatus.COMPLETED,
        MeasurementStatus.REJECTED,
        MeasurementStatus.TIMED_OUT,
        MeasurementStatus.FAILED,
    }
)


class ActiveMeasurementExistsError(Exception):
    """Raised when attempting to create a measurement while another is still active."""


@dataclass(slots=True)
class MeasurementRecord:
    id: int
    device_measurement_id: str | None
    device_result_id: str | None
    port: int
    status: MeasurementStatus
    device_status: str | None
    parameters: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    deadline: datetime | None
    finished_at: datetime | None
    progress: float
    fetch_attempts: int
    error_code: str | None
    error_message: str | None
    external_ref: dict[str, Any] | None = None


@dataclass(slots=True)
class ResultSummary:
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
