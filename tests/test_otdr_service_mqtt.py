from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.models.measurement import MeasurementRecord, MeasurementStatus
from app.services.otdr_services import MeasurementService


@pytest.mark.asyncio
async def test_fetching_result_saves_and_publishes_cidm() -> None:
    cidm = {"id": "result-1", "events": [{"position": 3.2}]}
    repository = AsyncMock()
    client = AsyncMock()
    client.get_result_cidm.return_value = cidm
    client.get_result_sor.return_value = b"sor-data"
    publisher = AsyncMock()
    service = MeasurementService(
        repository=repository,
        client=client,
        settings=Settings(_env_file=None),
        result_publisher=publisher,
    )
    measurement = MeasurementRecord(
        id=12,
        device_measurement_id="device-measurement-12",
        device_result_id="result-1",
        port=1,
        status=MeasurementStatus.FETCHING_RESULT,
        device_status="Completed",
        parameters={},
        created_at=datetime.now(timezone.utc),
        started_at=None,
        deadline=None,
        finished_at=None,
        progress=0.95,
        fetch_attempts=0,
        error_code=None,
        error_message=None,
    )

    await service._fetch_results(measurement)

    repository.complete_with_result.assert_awaited_once()
    publisher.publish_result.assert_awaited_once_with("12", cidm)
