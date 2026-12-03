from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import  get_settings
from app.routers.api import api_router
from app.utils.logging import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
    )
   
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
