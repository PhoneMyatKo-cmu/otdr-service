from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Response, status

from app.core.dependencies import get_measurement_service
from app.models.measurement import MeasurementStatus
from app.schemas.measurement import (
    ApiErrorResponse,
    MeasurementCreateRequest,
    MeasurementListResponse,
    MeasurementResponse,
)
from app.services.otdr_services import MeasurementService

router = APIRouter()


@router.post(
    "",
    response_model=MeasurementResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        409: {"model": ApiErrorResponse},
        422: {"model": ApiErrorResponse},
        502: {"model": ApiErrorResponse},
    },
)
async def start_measurement(
    payload: MeasurementCreateRequest = Body(default_factory=MeasurementCreateRequest),
    service: MeasurementService = Depends(get_measurement_service),
) -> MeasurementResponse:
    record = await service.start_measurement(payload.to_client_request(),payload.external_ref)
    return MeasurementResponse.from_record(record)


@router.get("", response_model=MeasurementListResponse)
async def list_measurements(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: MeasurementStatus | None = Query(default=None, alias="status"),
    port: int | None = Query(default=None, ge=1, le=64),
    service: MeasurementService = Depends(get_measurement_service),
) -> MeasurementListResponse:
    items, total = await service.list_measurements(
        limit=limit,
        offset=offset,
        status=status_filter,
        port=port,
    )
    return MeasurementListResponse(
        items=[MeasurementResponse.from_record(record, summary) for record, summary in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{measurement_id}",
    response_model=MeasurementResponse,
    responses={404: {"model": ApiErrorResponse}},
)
async def get_measurement(
    measurement_id: int,
    service: MeasurementService = Depends(get_measurement_service),
) -> MeasurementResponse:
    record, summary = await service.get_measurement(measurement_id)
    return MeasurementResponse.from_record(record, summary)


@router.get(
    "/{measurement_id}/cidm",
    responses={
        404: {"model": ApiErrorResponse},
        409: {"model": ApiErrorResponse},
    },
)
async def get_measurement_cidm(
    measurement_id: int,
    service: MeasurementService = Depends(get_measurement_service),
) -> dict[str, Any]:
    return await service.get_result_cidm(measurement_id)


@router.get(
    "/{measurement_id}/sor",
    responses={
        404: {"model": ApiErrorResponse},
        409: {"model": ApiErrorResponse},
    },
)
async def get_measurement_sor(
    measurement_id: int,
    service: MeasurementService = Depends(get_measurement_service),
) -> Response:
    blob = await service.get_result_sor(measurement_id)
    return Response(
        content=blob,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="measurement-{measurement_id}.sor"',
        },
    )
