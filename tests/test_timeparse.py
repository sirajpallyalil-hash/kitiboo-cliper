"""Tiny dependency-free tests for the time parser. Run: python tests/test_timeparse.py"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.timeparse import parse_when, pretty  # noqa: E402

TZ = "Asia/Kolkata"


def check(label: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(label)
    print(f"ok  {label}")


def main() -> None:
    dt = parse_when("6pm", TZ)
    check("6pm -> 18:00", dt is not None and dt.hour == 18 and dt.minute == 0)

    dt = parse_when("18:30", TZ)
    check("18:30 -> 18:30", dt is not None and (dt.hour, dt.minute) == (18, 30))

    dt = parse_when("9am", TZ)
    check("9am -> 09:00", dt is not None and (dt.hour, dt.minute) == (9, 0))

    dt = parse_when("12am", TZ)
    check("12am -> 00:00", dt is not None and dt.hour == 0)

    dt = parse_when("12pm", TZ)
    check("12pm -> 12:00", dt is not None and dt.hour == 12)

    dt = parse_when("tomorrow 9am", TZ)
    now_tz = datetime.now(ZoneInfo(TZ))
    tomorrow = (now_tz + timedelta(days=1)).date()
    check("tomorrow 9am -> tomorrow", dt is not None and dt.date() == tomorrow)

    dt = parse_when("today 9am", TZ)
    check("today 9am -> today", dt is not None and dt.date() == now_tz.date())

    dt = parse_when("in 2 hours", TZ)
    check(
        "in 2 hours -> ~2h",
        dt is not None and 1.9 <= (dt - datetime.now(dt.tzinfo)).total_seconds() / 3600 <= 2.1,
    )

    dt = parse_when("now", TZ)
    check(
        "now -> within 15s",
        dt is not None and 0 <= (dt - datetime.now(dt.tzinfo)).total_seconds() <= 15,
    )

    dt = parse_when("2026-12-05 21:00", TZ)
    check(
        "ISO -> exact",
        dt is not None
        and (dt.year, dt.month, dt.day, dt.hour, dt.minute) == (2026, 12, 5, 21, 0),
    )

    check("banana -> None", parse_when("banana", TZ) is None)
    check("25:00 -> None", parse_when("25:00", TZ) is None)

    check("pretty formats", pretty(datetime(2026, 12, 5, 21, 5)) == "Sat 5 Dec, 9:05 PM")

    print("\nAll time parser tests passed.")


if __name__ == "__main__":
    main()
