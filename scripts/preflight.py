"""Preflight check: what is configured and what still needs a token.

Run from the project root:

    python scripts/preflight.py
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app import config  # noqa: E402


def mark(ok: bool) -> str:
    return "[ OK ]" if ok else "[MISS]"


def check_timezone() -> bool:
    try:
        ZoneInfo(config.TIMEZONE)
        return True
    except Exception:  # noqa: BLE001
        return False


def check_telegram() -> str:
    if not config.TELEGRAM_BOT_TOKEN:
        return "missing token"
    try:
        resp = httpx.get(
            f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getMe", timeout=10
        )
        data = resp.json()
        if data.get("ok"):
            return "@" + str(data["result"].get("username"))
        return "invalid: " + str(data.get("description"))
    except Exception as exc:  # noqa: BLE001
        return f"network error: {exc}"


def check_instagram() -> str:
    if not config.INSTAGRAM_ENABLED:
        return "missing IG_USER_ID or META_ACCESS_TOKEN"
    try:
        resp = httpx.get(
            f"https://graph.facebook.com/{config.GRAPH_VERSION}/{config.IG_USER_ID}",
            params={"fields": "username", "access_token": config.META_ACCESS_TOKEN},
            timeout=10,
        )
        data = resp.json()
        if "error" in data:
            return "token error: " + str(data["error"].get("message"))
        return "@" + str(data.get("username"))
    except Exception as exc:  # noqa: BLE001
        return f"network error: {exc}"


def main() -> int:
    print("Kitiboo Cliper - preflight\n")

    tz_ok = check_timezone()
    print(f"{mark(tz_ok)} TIMEZONE = {config.TIMEZONE}" + ("" if tz_ok else "  (invalid)"))
    print(f"{mark(bool(config.GEMINI_API_KEY))} GEMINI_API_KEY (AI captions; OCR fallback if missing)")

    ffmpeg = bool(shutil.which("ffmpeg"))
    ffprobe = bool(shutil.which("ffprobe"))
    print(f"{mark(ffmpeg)} ffmpeg" + ("" if ffmpeg else "  (install ffmpeg and add to PATH)"))
    print(f"{mark(ffprobe)} ffprobe")

    print()
    print(f"{mark(config.INSTAGRAM_ENABLED)} Instagram token      {check_instagram()}")
    print(
        f"{mark(config.YOUTUBE_ENABLED)} YouTube credentials   "
        + ("present" if config.YOUTUBE_ENABLED else "missing (run scripts/get_youtube_token.py)")
    )
    print(
        f"{mark(bool(config.PUBLIC_BASE_URL))} PUBLIC_BASE_URL       "
        + (config.PUBLIC_BASE_URL or "(needed for Instagram; auto-set on Render)")
    )

    print()
    print(f"{mark(config.DRY_RUN)} DRY_RUN = {config.DRY_RUN}")

    print()
    if config.TELEGRAM_BOT_TOKEN:
        print("Telegram bot: " + check_telegram())
    else:
        print("Telegram bot: MISSING TELEGRAM_BOT_TOKEN")

    ready = bool(config.TELEGRAM_BOT_TOKEN) and (
        config.INSTAGRAM_ENABLED or config.YOUTUBE_ENABLED or config.DRY_RUN
    )
    print()
    print("Core setup ready." if ready else "Not ready yet - see the [MISS] items above.")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
