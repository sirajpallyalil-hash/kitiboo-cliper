"""FastAPI entrypoint: health check, public media hosting, and the bot task."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    task: asyncio.Task | None = None
    if config.TELEGRAM_BOT_TOKEN:
        task = asyncio.create_task(run_bot())
    else:
        log.warning("TELEGRAM_BOT_TOKEN is not set - bot will not start")

    if not config.PUBLIC_BASE_URL:
        log.warning("PUBLIC_BASE_URL is not set - Instagram publishing will fail")

    scheduler.start()

    yield

    if task:
        task.cancel()
        try:
            await task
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
        "youtube": bool(config.YOUTUBE_REFRESH_TOKEN),
        "public_url": bool(config.PUBLIC_BASE_URL),
    }
