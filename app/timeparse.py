"""Parse human-friendly posting times (stdlib only, easy to unit test)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def _resolve(
    base: datetime, hour: int, minute: int, now: datetime, roll: bool
) -> datetime | None:
    if hour > 23 or minute > 59:
        return None
    dt = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if roll and base.date() == now.date() and dt <= now:
        dt += timedelta(days=1)
    return dt


def parse_when(text: str, tz_name: str) -> datetime | None:
    """Parse '6pm', '18:30', 'tomorrow 9am', 'in 2 hours', 'now', or ISO."""
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz)
    raw = text.strip().lower()

    if raw in {"now", "post now", "immediately"}:
        return now + timedelta(seconds=5)

    relative = re.search(
        r"in\s+(\d+)\s*(min|mins|minute|minutes|hour|hours|hr|hrs|h)\b", raw
    )
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        if unit.startswith("h"):
            return now + timedelta(hours=amount)
        return now + timedelta(minutes=amount)

    explicit_day = "today" in raw or "tomorrow" in raw
    base = now
    if "tomorrow" in raw:
        base = now + timedelta(days=1)
    elif "today" in raw:
        base = now

    cleaned = re.sub(r"\b(today|tomorrow|at|on|sharp)\b", " ", raw)
    cleaned = cleaned.replace(",", " ").strip()

    iso = re.search(r"(\d{4})-(\d{2})-(\d{2})[ t](\d{1,2}):(\d{2})", cleaned)
    if iso:
        year, month, day, hour, minute = map(int, iso.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            return None

    twelve = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", cleaned)
    if twelve:
        hour = int(twelve.group(1)) % 12
        minute = int(twelve.group(2) or 0)
        if twelve.group(3) == "pm":
            hour += 12
        return _resolve(base, hour, minute, now, roll=not explicit_day)

    twenty_four = re.search(r"\b(\d{1,2}):(\d{2})\b", cleaned)
    if twenty_four:
        return _resolve(
            base,
            int(twenty_four.group(1)),
            int(twenty_four.group(2)),
            now,
            roll=not explicit_day,
        )

    return None


def pretty(dt: datetime) -> str:
    """e.g. 'Wed 02 Dec, 09:05 PM' -> 'Wed 2 Dec, 9:05 PM'."""
    return dt.strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
