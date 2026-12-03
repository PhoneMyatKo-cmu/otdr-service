from datetime import datetime, timezone
import re

_ISO_DURATION_RE = re.compile(
    r"^PT(?:(?P<h>\d+(?:\.\d+)?)H)?(?:(?P<m>\d+(?:\.\d+)?)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?$"
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso_duration_seconds(value: str | None) -> float | None:
    """Parse an EXFO ISO 8601 duration (e.g. 'PT8.4862075S', 'PT1M5.2S') into seconds."""
    if not value or not isinstance(value, str):
        return None
    match = _ISO_DURATION_RE.match(value.strip())
    if not match or not any(match.groups()):
        return None
    hours = float(match.group("h") or 0.0)
    minutes = float(match.group("m") or 0.0)
    seconds = float(match.group("s") or 0.0)
    return hours * 3600.0 + minutes * 60.0 + seconds


def parse_device_timestamp(value: str | None) -> datetime | None:
    """Parse an EXFO UTC ISO 8601 timestamp (including 7-digit fractional seconds)."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
