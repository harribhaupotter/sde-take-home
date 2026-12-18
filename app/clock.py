"""The service's notion of "now" and its time zone.

The brief fixes "now" in data/meta.json; the system clock is never read. Tests may move
"now" with `set_now` to probe time boundaries.
"""

from datetime import UTC, datetime, timedelta, timezone

# Asia/Kolkata has had no daylight saving since 1945, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

_now: datetime | None = None


def set_now(value: datetime) -> None:
    if value.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    global _now
    _now = value


def now() -> datetime:
    if _now is None:
        raise RuntimeError("clock not initialised; the store sets it from meta.json")
    return _now


def to_ist(value: datetime) -> datetime:
    return value.astimezone(IST)


def iso_ist(value: datetime) -> str:
    """Format a datetime the way the dataset and sample calls do: 2026-12-22T18:00:00+05:30."""
    return to_ist(value).isoformat()


def parse_datetime(text: str) -> datetime:
    """Parse an ISO 8601 datetime; a time without an offset is read as IST.

    Raises ValueError on anything that is not a full date and time.
    """
    if "T" not in text and " " not in text:
        raise ValueError("needs a date and a time")
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    value = value.replace(tzinfo=IST) if value.tzinfo is None else value
    try:  # times at the very edge of what Python can represent overflow once shifted or extended
        value.astimezone(UTC) + timedelta(days=1)
        value.astimezone(UTC) - timedelta(days=1)
    except OverflowError:
        raise ValueError("is out of range") from None
    return value
