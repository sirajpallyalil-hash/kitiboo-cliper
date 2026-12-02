"""FastAPI entrypoint: health check, public media hosting, and the bot task."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import config, scheduler
from .bot import run_bot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
config.WORK_DIR.mkdir(parents=True, exist_ok=True)


async def _keepalive() -> None:
    """Ping our own /health so Render never sees 15 minutes of silence.

    Render's free tier counts *inbound* traffic only; the bot's Telegram
    polling is outbound, so this keeps the service from being spun down.
    """
    if not config.PUBLIC_BASE_URL:
        return
    url = f"{config.PUBLIC_BASE_URL}/health"
    interval = max(60, config.SELF_PING_MINUTES * 60)
    while True:
        await asyncio.sleep(interval)
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                await client.get(url)
            log.info("keepalive ping ok")
        except Exception as exc:  # noqa: BLE001
            log.warning("keepalive ping failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task: asyncio.Task | None = None
    keepalive: asyncio.Task | None = None
    if config.TELEGRAM_BOT_TOKEN:
        task = asyncio.create_task(run_bot())
    else:
        log.warning("TELEGRAM_BOT_TOKEN is not set - bot will not start")

    if not config.PUBLIC_BASE_URL:
        log.warning("PUBLIC_BASE_URL is not set - Instagram publishing will fail")
    else:
        keepalive = asyncio.create_task(_keepalive())

    scheduler.start()

    yield

    for running in (task, keepalive):
        if running:
            running.cancel()
            try:
                await running
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Kitiboo Cliper", lifespan=lifespan)

# Public host for clips that Instagram fetches by URL.
app.mount("/media", StaticFiles(directory=str(config.MEDIA_DIR)), name="media")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "telegram": bool(config.TELEGRAM_BOT_TOKEN),
        "instagram": bool(config.IG_USER_ID and config.META_ACCESS_TOKEN),
        "youtube": bool(config.YOUTUBE_ENABLED),
        # Which piece of the YouTube setup is missing (booleans only, no secrets).
        "youtube_client": bool(config.YOUTUBE_CLIENT_ID),
        "youtube_secret": bool(config.YOUTUBE_CLIENT_SECRET),
        "youtube_refresh": bool(config.YOUTUBE_REFRESH_TOKEN),
        "public_url": bool(config.PUBLIC_BASE_URL),
        "dry_run": config.DRY_RUN,
        "timezone": config.TIMEZONE,
        "gemini": bool(config.GEMINI_API_KEY),
        "fixed_caption": config.USE_FIXED_CAPTION,
        "cookies": bool(
            config.COOKIES_FILE
            or config.COOKIES_B64
            or (config.DATA_DIR / "cookies.txt").exists()
        ),
        "cookies_file": bool(
            config.COOKIES_FILE and Path(config.COOKIES_FILE).exists()
        ),
        "commit": (os.getenv("RENDER_GIT_COMMIT") or "")[:7],
    }
