import asyncio
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any

import aiosqlite

from app.models.measurement import (
    ActiveMeasurementExistsError,
    MeasurementRecord,
    MeasurementStatus,
    ResultSummary,
)
from app.repositories.base import BaseRepository

_SUMMARY_COLUMNS = (
    "length_m",
    "loss_db",
    "global_verdict",
    "analysis_status",
    "has_fault",
    "has_error",
    "wavelength_nm",
    "pulse_ns",
    "range_m",
    "injection_level_db",
    "live_fiber_power",
    "event_count",
)


def _dt_to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _iso_to_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value)


def _bool_to_int(value: bool | None) -> int | None:
    if value is None:
        return None
    return int(value)


def _int_to_bool(value: int | None) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _row_to_measurement(row: aiosqlite.Row) -> MeasurementRecord:
    return MeasurementRecord(
        id=row["id"],
        device_measurement_id=row["device_measurement_id"],
        device_result_id=row["device_result_id"],
        port=row["port"],
        status=MeasurementStatus(row["status"]),
        device_status=row["device_status"],
        parameters=json.loads(row["parameters"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        started_at=_iso_to_dt(row["started_at"]),
        deadline=_iso_to_dt(row["deadline"]),
        finished_at=_iso_to_dt(row["finished_at"]),
        progress=row["progress"],
        fetch_attempts=row["fetch_attempts"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        external_ref=(
            json.loads(row["external_ref_json"])
            if row["external_ref_json"] is not None
            else None
        ),
    )


def _row_to_summary(row: aiosqlite.Row, prefix: str = "") -> ResultSummary:
    return ResultSummary(
        length_m=row[f"{prefix}length_m"],
        loss_db=row[f"{prefix}loss_db"],
        global_verdict=row[f"{prefix}global_verdict"],
        analysis_status=row[f"{prefix}analysis_status"],
        has_fault=_int_to_bool(row[f"{prefix}has_fault"]),
        has_error=_int_to_bool(row[f"{prefix}has_error"]),
        wavelength_nm=row[f"{prefix}wavelength_nm"],
        pulse_ns=row[f"{prefix}pulse_ns"],
        range_m=row[f"{prefix}range_m"],
        injection_level_db=row[f"{prefix}injection_level_db"],
        live_fiber_power=row[f"{prefix}live_fiber_power"],
        event_count=row[f"{prefix}event_count"],
    )


class MeasurementRepository(BaseRepository[MeasurementRecord]):
    """SQLite persistence for OTDR measurements and their results."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._write_lock = asyncio.Lock()

    async def create_pending(
        self,
        *,
        port: int,
        parameters: dict[str, Any],
        created_at: datetime,
        external_ref: dict[str, Any] | None = None,
    ) -> MeasurementRecord:
        created_iso = _dt_to_iso(created_at)
        assert created_iso is not None
        params_json = json.dumps(parameters)
        external_ref_json = (
            json.dumps(external_ref) if external_ref is not None else None
        )

        async with self._write_lock:
            try:
                cursor = await self._conn.execute(
                    """
                    INSERT INTO measurements (
                        port, status, parameters, created_at, external_ref_json
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        port,
                        MeasurementStatus.PENDING.value,
                        params_json,
                        created_iso,
                        external_ref_json,
                    ),
                )
                measurement_id = cursor.lastrowid
                await self._conn.commit()
            except sqlite3.IntegrityError as exc:
                await self._conn.rollback()
                if "one_active_measurement" in str(exc):
                    raise ActiveMeasurementExistsError(
                        "An active measurement is already in progress"
                    ) from exc
                raise

        assert measurement_id is not None
        return MeasurementRecord(
            id=measurement_id,
            device_measurement_id=None,
            device_result_id=None,
            port=port,
            status=MeasurementStatus.PENDING,
            device_status=None,
            parameters=parameters,
            created_at=created_at.astimezone(timezone.utc),
            started_at=None,
            deadline=None,
            finished_at=None,
            progress=0.0,
            fetch_attempts=0,
            error_code=None,
            error_message=None,
            external_ref=external_ref,
        )

    async def get_active(self) -> MeasurementRecord | None:
        cursor = await self._conn.execute(
            """
            SELECT * FROM measurements
            WHERE status IN ('PENDING', 'RUNNING', 'FETCHING_RESULT')
            LIMIT 1
            """
        )
        row = await cursor.fetchone()
        return _row_to_measurement(row) if row is not None else None

    async def get_by_id(self, measurement_id: int) -> MeasurementRecord | None:
        cursor = await self._conn.execute(
            "SELECT * FROM measurements WHERE id = ?",
            (measurement_id,),
        )
        row = await cursor.fetchone()
        return _row_to_measurement(row) if row is not None else None

    async def get_result_summary(self, measurement_id: int) -> ResultSummary | None:
        cols = ", ".join(_SUMMARY_COLUMNS)
        cursor = await self._conn.execute(
            f"SELECT {cols} FROM results WHERE measurement_id = ?",
            (measurement_id,),
        )
        row = await cursor.fetchone()
        return _row_to_summary(row) if row is not None else None

    async def get_result_cidm(self, measurement_id: int) -> str | None:
        cursor = await self._conn.execute(
            "SELECT cidm_json FROM results WHERE measurement_id = ?",
            (measurement_id,),
        )
        row = await cursor.fetchone()
        return row["cidm_json"] if row is not None else None

    async def get_result_sor(self, measurement_id: int) -> bytes | None:
        cursor = await self._conn.execute(
            "SELECT sor_blob FROM results WHERE measurement_id = ?",
            (measurement_id,),
        )
        row = await cursor.fetchone()
        return bytes(row["sor_blob"]) if row is not None else None

    async def list_measurements(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        status: MeasurementStatus | None = None,
        port: int | None = None,
    ) -> tuple[list[tuple[MeasurementRecord, ResultSummary | None]], int]:
        clauses: list[str] = []
        params: list[Any] = []

        if status is not None:
            clauses.append("m.status = ?")
            params.append(status.value)
        if port is not None:
            clauses.append("m.port = ?")
            params.append(port)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        count_cursor = await self._conn.execute(
            f"SELECT COUNT(*) AS cnt FROM measurements m {where_sql}",
            params,
        )
        count_row = await count_cursor.fetchone()
        total = int(count_row["cnt"]) if count_row is not None else 0

        summary_select = ", ".join(f"r.{col} AS r_{col}" for col in _SUMMARY_COLUMNS)
        query = f"""
            SELECT m.*, r.measurement_id AS r_measurement_id, {summary_select}
            FROM measurements m
            LEFT JOIN results r ON r.measurement_id = m.id
            {where_sql}
            ORDER BY m.id DESC
            LIMIT ? OFFSET ?
        """
        cursor = await self._conn.execute(query, [*params, limit, offset])
        rows = await cursor.fetchall()

        items: list[tuple[MeasurementRecord, ResultSummary | None]] = []
        for row in rows:
            measurement = _row_to_measurement(row)
            summary = (
                _row_to_summary(row, prefix="r_")
                if row["r_measurement_id"] is not None
                else None
            )
            items.append((measurement, summary))
        return items, total

    async def mark_running(
        self,
        measurement_id: int,
        *,
        device_measurement_id: str,
        started_at: datetime,
        deadline: datetime,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET status = ?,
                    device_measurement_id = ?,
                    started_at = ?,
                    deadline = ?
                WHERE id = ? AND status = ?
                """,
                (
                    MeasurementStatus.RUNNING.value,
                    device_measurement_id,
                    _dt_to_iso(started_at),
                    _dt_to_iso(deadline),
                    measurement_id,
                    MeasurementStatus.PENDING.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def mark_rejected(
        self,
        measurement_id: int,
        *,
        finished_at: datetime,
        error_code: str,
        error_message: str,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET status = ?,
                    finished_at = ?,
                    error_code = ?,
                    error_message = ?
                WHERE id = ? AND status = ?
                """,
                (
                    MeasurementStatus.REJECTED.value,
                    _dt_to_iso(finished_at),
                    error_code,
                    error_message,
                    measurement_id,
                    MeasurementStatus.PENDING.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def mark_failed(
        self,
        measurement_id: int,
        *,
        expected_status: MeasurementStatus,
        finished_at: datetime,
        error_code: str,
        error_message: str,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET status = ?,
                    finished_at = ?,
                    error_code = ?,
                    error_message = ?
                WHERE id = ? AND status = ?
                """,
                (
                    MeasurementStatus.FAILED.value,
                    _dt_to_iso(finished_at),
                    error_code,
                    error_message,
                    measurement_id,
                    expected_status.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def mark_timed_out(
        self,
        measurement_id: int,
        *,
        finished_at: datetime,
        error_message: str,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET status = ?,
                    finished_at = ?,
                    error_code = ?,
                    error_message = ?
                WHERE id = ? AND status = ?
                """,
                (
                    MeasurementStatus.TIMED_OUT.value,
                    _dt_to_iso(finished_at),
                    "TIMED_OUT",
                    error_message,
                    measurement_id,
                    MeasurementStatus.RUNNING.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def update_running_progress(
        self,
        measurement_id: int,
        *,
        device_status: str,
        progress: float,
        started_at: datetime | None = None,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET device_status = ?,
                    progress = ?,
                    started_at = COALESCE(?, started_at)
                WHERE id = ? AND status = ?
                """,
                (
                    device_status,
                    progress,
                    _dt_to_iso(started_at),
                    measurement_id,
                    MeasurementStatus.RUNNING.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def mark_fetching_result(
        self,
        measurement_id: int,
        *,
        device_result_id: str,
        device_status: str,
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET status = ?,
                    device_result_id = ?,
                    device_status = ?
                WHERE id = ? AND status = ?
                """,
                (
                    MeasurementStatus.FETCHING_RESULT.value,
                    device_result_id,
                    device_status,
                    measurement_id,
                    MeasurementStatus.RUNNING.value,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def increment_fetch_attempts(self, measurement_id: int) -> int | None:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE measurements
                SET fetch_attempts = fetch_attempts + 1
                WHERE id = ? AND status = ?
                RETURNING fetch_attempts
                """,
                (measurement_id, MeasurementStatus.FETCHING_RESULT.value),
            )
            row = await cursor.fetchone()
            await self._conn.commit()
            return int(row["fetch_attempts"]) if row is not None else None

    async def complete_with_result(
        self,
        measurement_id: int,
        *,
        finished_at: datetime,
        cidm_json: str,
        sor_blob: bytes,
        summary: ResultSummary,
    ) -> bool:
        finished_iso = _dt_to_iso(finished_at)
        assert finished_iso is not None

        async with self._write_lock:
            try:
                cursor = await self._conn.execute(
                    """
                    UPDATE measurements
                    SET status = ?,
                        progress = 1.0,
                        finished_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (
                        MeasurementStatus.COMPLETED.value,
                        finished_iso,
                        measurement_id,
                        MeasurementStatus.FETCHING_RESULT.value,
                    ),
                )
                if cursor.rowcount != 1:
                    await self._conn.rollback()
                    return False

                await self._conn.execute(
                    """
                    INSERT INTO results (
                        measurement_id,
                        cidm_json,
                        sor_blob,
                        length_m,
                        loss_db,
                        global_verdict,
                        analysis_status,
                        has_fault,
                        has_error,
                        wavelength_nm,
                        pulse_ns,
                        range_m,
                        injection_level_db,
                        live_fiber_power,
                        event_count,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        measurement_id,
                        cidm_json,
                        sor_blob,
                        summary.length_m,
                        summary.loss_db,
                        summary.global_verdict,
                        summary.analysis_status,
                        _bool_to_int(summary.has_fault),
                        _bool_to_int(summary.has_error),
                        summary.wavelength_nm,
                        summary.pulse_ns,
                        summary.range_m,
                        summary.injection_level_db,
                        summary.live_fiber_power,
                        summary.event_count,
                        finished_iso,
                    ),
                )
                await self._conn.commit()
                return True
            except Exception:
                await self._conn.rollback()
                raise
