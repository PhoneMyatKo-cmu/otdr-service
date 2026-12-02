from typing import Generic, TypeVar

T = TypeVar("T")


class BaseRepository(Generic[T]):
    """Base repository interface for data access or external API clients."""
