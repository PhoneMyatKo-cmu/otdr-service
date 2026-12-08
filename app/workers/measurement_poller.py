import asyncio
import logging

from app.services.otdr_services import MeasurementService

logger = logging.getLogger(__name__)


async def run_poller(service: MeasurementService, interval_s: float = 1.0) -> None:
    """Background loop that advances the active measurement one step per tick."""
    logger.info("Measurement poller started (interval=%.2fs)", interval_s)
    try:
        while True:
            try:
                await service.tick()
            except Exception:
                logger.exception("Measurement poller tick failed")
            await asyncio.sleep(interval_s)
    except asyncio.CancelledError:
        logger.info("Measurement poller stopped")
        raise
