"""Beijing time for timestamp output and local business timestamps."""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
LOCAL_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


def beijing_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(BEIJING)


def parse_beijing_time(value):
    if isinstance(value, str) and LOCAL_DATETIME.fullmatch(value):
        return datetime.fromisoformat(value).replace(tzinfo=BEIJING)
    return value


def format_beijing_time(value: datetime) -> str:
    return beijing_time(value).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def format_timestamps(value):
    """Format timestamps in output without changing the underlying payload."""
    if isinstance(value, dict):
        return {
            key: _format_timestamp(item) if isinstance(key, str) and key.endswith(("_at", "_time"))
            else format_timestamps(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [format_timestamps(item) for item in value]
    return value


def _format_timestamp(value):
    if isinstance(value, str) and len(value) >= 19 and value[10] in "T ":
        if LOCAL_DATETIME.fullmatch(value):
            return value
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        return format_beijing_time(value)
    return format_timestamps(value)
