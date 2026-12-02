from app.core.config import get_settings
from app.repositories.health_repository import HealthRepository
from app.schemas.health import HealthResponse
from app.utils.datetime import utc_now


class HealthService:
    def __init__(self, repository: HealthRepository) -> None:
        self._repository = repository
        self._settings = get_settings()

    async def get_health_status(self) -> HealthResponse:
        status = await self._repository.check_status()
        return HealthResponse(
            status=status,
            service=self._settings.app_name,
            environment=self._settings.app_env,
            timestamp=utc_now(),
        )
