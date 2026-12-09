from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from app.core.database import close_database, open_database
from app.models.measurement import (
    ActiveMeasurementExistsError,
    MeasurementStatus,
    ResultSummary,
)
from app.repositories.measurement_repository import MeasurementRepository
from app.schemas.measurement import MeasurementResponse


@pytest_asyncio.fixture
async def repo():
    conn = await open_database(":memory:")
    try:
        yield MeasurementRepository(conn)
    finally:
        await close_database(conn)


def _utc(offset_s: int = 0) -> datetime:
    return datetime(2026, 12, 3, 3, 30, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


@pytest.mark.asyncio
async def test_create_pending_and_get_active(repo: MeasurementRepository) -> None:
    external_ref = {"system": "inventory", "ticket": "ABC-123"}
    created = await repo.create_pending(
        port=1,
        parameters={"duration_s": 15, "wavelength_nm": 1650},
        created_at=_utc(0),
        external_ref=external_ref,
    )
    assert created.id == 1
    assert created.status == MeasurementStatus.PENDING
    assert created.port == 1
    assert created.external_ref == external_ref

    active = await repo.get_active()
    assert active is not None
    assert active.id == 1
    assert active.parameters == {"duration_s": 15, "wavelength_nm": 1650}
    assert active.external_ref == external_ref
    response = MeasurementResponse.from_record(active)
    assert response.model_dump()["external_ref"] == external_ref


@pytest.mark.asyncio
async def test_single_active_invariant_across_active_states(repo: MeasurementRepository) -> None:
    m1 = await repo.create_pending(port=1, parameters={}, created_at=_utc(0))

    # Blocked while PENDING
    with pytest.raises(ActiveMeasurementExistsError):
        await repo.create_pending(port=2, parameters={}, created_at=_utc(1))

    # Blocked while RUNNING
    assert await repo.mark_running(
        m1.id,
        device_measurement_id="dev-1",
        started_at=_utc(1),
        deadline=_utc(26),
    )
    with pytest.raises(ActiveMeasurementExistsError):
        await repo.create_pending(port=2, parameters={}, created_at=_utc(2))

    # Blocked while FETCHING_RESULT
    assert await repo.mark_fetching_result(
        m1.id,
        device_result_id="dev-1",
        device_status="Completed",
    )
    with pytest.raises(ActiveMeasurementExistsError):
        await repo.create_pending(port=2, parameters={}, created_at=_utc(3))


@pytest.mark.asyncio
async def test_new_measurement_allowed_after_terminal_state(repo: MeasurementRepository) -> None:
    m1 = await repo.create_pending(port=1, parameters={}, created_at=_utc(0))
    assert await repo.mark_rejected(
        m1.id,
        finished_at=_utc(1),
        error_code="DEVICE_BUSY",
        error_message="Already running",
    )
    assert await repo.get_active() is None

    m2 = await repo.create_pending(port=2, parameters={}, created_at=_utc(2))
    assert m2.id == 2
    assert m2.status == MeasurementStatus.PENDING


@pytest.mark.asyncio
async def test_happy_path_and_result_reads(repo: MeasurementRepository) -> None:
    m = await repo.create_pending(port=12, parameters={"duration_s": 15}, created_at=_utc(0))
    assert await repo.mark_running(
        m.id,
        device_measurement_id="dev-uuid-1",
        started_at=_utc(1),
        deadline=_utc(26),
    )
    assert await repo.update_running_progress(
        m.id,
        device_status="InProgress",
        progress=0.55,
    )
    assert await repo.mark_fetching_result(
        m.id,
        device_result_id="dev-uuid-1",
        device_status="Completed",
    )
    assert await repo.increment_fetch_attempts(m.id) == 1
    assert await repo.increment_fetch_attempts(m.id) == 2

    summary = ResultSummary(
        length_m=1246.6,
        loss_db=0.45,
        global_verdict="Pass",
        analysis_status="Valid",
        has_fault=False,
        has_error=False,
        wavelength_nm=1650.0,
        pulse_ns=3.0,
        range_m=1250.0,
        injection_level_db=10.6,
        live_fiber_power="<-58.36",
        event_count=2,
    )
    assert await repo.complete_with_result(
        m.id,
        finished_at=_utc(18),
        cidm_json='{"id":"dev-uuid-1"}',
        sor_blob=b"Map\x00SOR-DATA",
        summary=summary,
    )

    loaded = await repo.get_by_id(m.id)
    assert loaded is not None
    assert loaded.status == MeasurementStatus.COMPLETED
    assert loaded.progress == 1.0
    assert loaded.fetch_attempts == 2
    assert await repo.get_active() is None

    assert await repo.get_result_summary(m.id) == summary
    assert await repo.get_result_cidm(m.id) == '{"id":"dev-uuid-1"}'
    assert await repo.get_result_sor(m.id) == b"Map\x00SOR-DATA"


@pytest.mark.asyncio
async def test_conditional_guard_and_complete_when_wrong_status(repo: MeasurementRepository) -> None:
    m = await repo.create_pending(port=1, parameters={}, created_at=_utc(0))

    # Cannot jump from PENDING directly to FETCHING_RESULT or COMPLETED
    assert not await repo.mark_fetching_result(
        m.id,
        device_result_id="dev-1",
        device_status="Completed",
    )
    assert await repo.increment_fetch_attempts(m.id) is None
    assert not await repo.complete_with_result(
        m.id,
        finished_at=_utc(1),
        cidm_json="{}",
        sor_blob=b"x",
        summary=ResultSummary(),
    )

    # Ensure row stayed PENDING and no orphan result was inserted
    loaded = await repo.get_by_id(m.id)
    assert loaded is not None
    assert loaded.status == MeasurementStatus.PENDING
    assert await repo.get_result_summary(m.id) is None


@pytest.mark.asyncio
async def test_list_measurements_filtering_and_pagination(repo: MeasurementRepository) -> None:
    # 1: port 1, COMPLETED (with result)
    m1 = await repo.create_pending(port=1, parameters={}, created_at=_utc(0))
    await repo.mark_running(m1.id, device_measurement_id="d1", started_at=_utc(1), deadline=_utc(26))
    await repo.mark_fetching_result(m1.id, device_result_id="d1", device_status="Completed")
    await repo.complete_with_result(
        m1.id,
        finished_at=_utc(18),
        cidm_json="{}",
        sor_blob=b"sor",
        summary=ResultSummary(length_m=100.0),
    )

    # 2: port 12, TIMED_OUT
    m2 = await repo.create_pending(port=12, parameters={}, created_at=_utc(30))
    await repo.mark_running(m2.id, device_measurement_id="d2", started_at=_utc(31), deadline=_utc(56))
    await repo.mark_timed_out(m2.id, finished_at=_utc(57), error_message="Deadline passed")

    # 3: port 12, FAILED
    m3 = await repo.create_pending(port=12, parameters={}, created_at=_utc(60))
    await repo.mark_failed(
        m3.id,
        expected_status=MeasurementStatus.PENDING,
        finished_at=_utc(61),
        error_code="POST_ERROR",
        error_message="Network down",
    )

    # Unfiltered newest-first + pagination
    items, total = await repo.list_measurements(limit=2, offset=0)
    assert total == 3
    assert [m.id for m, _ in items] == [3, 2]
    assert items[0][1] is None

    # Filter by port=12
    port12_items, port12_total = await repo.list_measurements(port=12)
    assert port12_total == 2
    assert [m.id for m, _ in port12_items] == [3, 2]

    # Filter by status=COMPLETED (includes ResultSummary)
    done_items, done_total = await repo.list_measurements(status=MeasurementStatus.COMPLETED)
    assert done_total == 1
    assert done_items[0][0].id == 1
    assert done_items[0][1] is not None
    assert done_items[0][1].length_m == 100.0
