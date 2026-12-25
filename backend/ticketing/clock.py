"""Single injectable server clock used everywhere in ticketing.

Never call datetime.now() or timezone.now() directly in business logic.
Tests can call set_clock() or use override_clock() to reproduce every
exact timestamp in Section 9 and Appendix B.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    DHAKA_TZ = ZoneInfo("Asia/Dhaka")
except ZoneInfoNotFoundError:
    # Bangladesh Standard Time is UTC+06:00 year-round (no DST).
    DHAKA_TZ = timezone(timedelta(hours=6), name="Asia/Dhaka")

_override_now: datetime | None = None


def now() -> datetime:
    """Return the current server time as a timezone-aware UTC datetime."""
    if _override_now is not None:
        return _override_now
    return datetime.now(timezone.utc)


def now_dhaka() -> datetime:
    """Return the current server time converted to Asia/Dhaka."""
    return now().astimezone(DHAKA_TZ)


def to_dhaka(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(DHAKA_TZ)


def set_clock(dt: datetime | None) -> None:
    global _override_now
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    _override_now = dt.astimezone(timezone.utc) if dt is not None else None


@contextmanager
def override_clock(dt: datetime) -> Iterator[None]:
    prev = _override_now
    set_clock(dt)
    try:
        yield
    finally:
        set_clock(prev)
