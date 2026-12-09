import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.database import close_database, open_database
from app.external.mqtt_publisher import MqttResultPublisher
from app.external.otdr_client import OtdrClient
from app.repositories.measurement_repository import MeasurementRepository
from app.routers.api import api_router
from app.schemas.measurement import ApiErrorResponse
from app.services.otdr_services import (
    DeviceBusyServiceError,
    DeviceCommunicationError,
    InvalidPortError,
    MeasurementNotFoundError,
    MeasurementService,
    ResultNotReadyError,
)
from app.utils.logging import setup_logging
from app.workers.measurement_poller import run_poller


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)

    conn = await open_database(settings.sqlite_db_path)
    repository = MeasurementRepository(conn)
    client = OtdrClient(settings)
    result_publisher = MqttResultPublisher(settings)
    service = MeasurementService(
        repository=repository,
        client=client,
        settings=settings,
        result_publisher=result_publisher,
    )

    app.state.measurement_service = service
    poller_task = asyncio.create_task(
        run_poller(service, interval_s=settings.otdr_poll_interval_s)
    )
    try:
        yield
    finally:
        poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await poller_task
        await client.aclose()
        await close_database(conn)


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DeviceBusyServiceError)
    async def handle_device_busy(_: Request, exc: DeviceBusyServiceError) -> JSONResponse:
        body = ApiErrorResponse(
            code="DEVICE_BUSY",
            message=str(exc),
            active_measurement_id=exc.active_measurement_id,
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=body.model_dump(),
        )

    @app.exception_handler(MeasurementNotFoundError)
    async def handle_not_found(_: Request, exc: MeasurementNotFoundError) -> JSONResponse:
        body = ApiErrorResponse(code="NOT_FOUND", message=str(exc))
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content=body.model_dump(),
        )

    @app.exception_handler(ResultNotReadyError)
    async def handle_result_not_ready(_: Request, exc: ResultNotReadyError) -> JSONResponse:
        body = ApiErrorResponse(code="RESULT_NOT_READY", message=str(exc))
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=body.model_dump(),
        )

    @app.exception_handler(InvalidPortError)
    async def handle_invalid_port(_: Request, exc: InvalidPortError) -> JSONResponse:
        body = ApiErrorResponse(code="INVALID_PORT", message=str(exc))
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=body.model_dump(),
        )

    @app.exception_handler(DeviceCommunicationError)
    async def handle_device_error(_: Request, exc: DeviceCommunicationError) -> JSONResponse:
        body = ApiErrorResponse(code="DEVICE_ERROR", message=str(exc))
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content=body.model_dump(),
        )


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
    )
    _register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
