from app.repositories.base import BaseRepository


class HealthRepository(BaseRepository[str]):
    async def check_status(self) -> str:
        # Replace or extend with DB / downstream service connectivity checks.
        return "ok"
