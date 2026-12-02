"""In-memory + JSON-persisted scheduler for timed publishing."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import httpx

from . import config
from .services import instagram, youtube

log = logging.getLogger(__name__)

JOBS_FILE = config.DATA_DIR / "jobs.json"


@dataclass
class Job:
    id: str
    chat_id: int
    run_at: str  # ISO-8601 datetime with timezone offset
    reel_url: str
    reel_file: str
    caption: str
    title: str
    hashtags: list[str]
    story_url: str | None = None
    story_file: str | None = None
    source_url: str = ""
    workdir: str | None = None


_jobs: dict[str, Job] = {}
_tasks: dict[str, asyncio.Task] = {}


# --------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------
def _save() -> None:
    try:
        JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(job) for job in _jobs.values()]
        tmp = JOBS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(JOBS_FILE)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not save jobs: %s", exc)


def _load() -> None:
    if not JOBS_FILE.exists():
        return
    try:
        raw = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        for item in raw:
            job = Job(**item)
            _jobs[job.id] = job
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load jobs: %s", exc)


def start() -> None:
    """Load persisted jobs and schedule them. Call from the app lifespan."""
    _load()
    for job in list(_jobs.values()):
        _spawn(job)
    if _jobs:
        log.info("scheduler: restored %d job(s)", len(_jobs))


def upcoming(chat_id: int | None = None) -> list[Job]:
    jobs = [j for j in _jobs.values() if chat_id is None or j.chat_id == chat_id]
    return sorted(jobs, key=lambda j: j.run_at)


# --------------------------------------------------------------------------
# public helpers
# --------------------------------------------------------------------------
def add(job: Job) -> None:
    _jobs[job.id] = job
    _save()
    _spawn(job)


def clear(chat_id: int) -> list[Job]:
    removed: list[Job] = []
    for job in [j for j in _jobs.values() if j.chat_id == chat_id]:
        task = _tasks.pop(job.id, None)
        if task and not task.done():
            task.cancel()
        _jobs.pop(job.id, None)
        _cleanup_files(job)
        removed.append(job)
    _save()
    return removed


# --------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------
def _spawn(job: Job) -> None:
    existing = _tasks.get(job.id)
    if existing and not existing.done():
        return
    _tasks[job.id] = asyncio.create_task(_run(job))


def _cleanup_files(job: Job) -> None:
    for path in (job.reel_file, job.story_file):
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    if job.workdir:
        shutil.rmtree(job.workdir, ignore_errors=True)


async def _notify(chat_id: int, text: str) -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        return
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.post(
                f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text[:4000],
                    "disable_web_page_preview": True,
                },
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("notify failed: %s", exc)


async def _run(job: Job) -> None:
    try:
        run_at = datetime.fromisoformat(job.run_at)
        delay = (run_at - datetime.now(run_at.tzinfo)).total_seconds()

        if delay < -3600:
            await _notify(
                job.chat_id,
                f"⚠️ Missed scheduled time ({run_at:%a %d %b %I:%M %p}); "
                f"skipped to avoid posting late.",
            )
            return

        if delay > 0:
            await asyncio.sleep(delay)

        await _publish(job)

    except asyncio.CancelledError:
        log.info("scheduled job %s cancelled", job.id)
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("scheduled job failed")
        await _notify(job.chat_id, f"❌ Scheduled post failed:\n{exc}")
    finally:
        _jobs.pop(job.id, None)
        _tasks.pop(job.id, None)
        _cleanup_files(job)
        _save()


async def _publish(job: Job) -> None:
    lines = ["⏰ Scheduled post is going out now…"]

    if config.DRY_RUN:
        lines.append("🧪 DRY RUN — nothing was actually posted.")
        lines.append(f"Would post: {job.title or 'clip'}")
        lines.append(f"\n📝 Caption:\n{job.caption}")
        await _notify(job.chat_id, "\n".join(lines))
        return

    ig_link: str | None = None
    ig_posted = False
    ig_error: str | None = None
    if config.INSTAGRAM_ENABLED:
        try:
            media_id = await instagram.publish_reel(job.reel_url, job.caption)
            ig_posted = True
            ig_link = await instagram.get_permalink(media_id)
        except Exception as exc:  # noqa: BLE001
            ig_error = str(exc)
            log.warning("scheduled instagram reel failed: %s", exc)

    story_status = "skipped"
    if config.INSTAGRAM_ENABLED and config.POST_STORY and job.story_url and not ig_error:
        try:
            await instagram.publish_story(job.story_url)
            story_status = "posted"
        except Exception as exc:  # noqa: BLE001
            story_status = f"failed ({exc})"
            log.warning("scheduled instagram story failed: %s", exc)

    yt_link: str | None = None
    yt_error: str | None = None
    if config.YOUTUBE_ENABLED:
        try:
            tags = [t.lstrip("#") for t in job.hashtags]
            yt_link = await asyncio.to_thread(
                youtube.upload_short, Path(job.reel_file), job.title, job.caption, tags
            )
        except Exception as exc:  # noqa: BLE001
            yt_error = str(exc)
            log.warning("scheduled youtube upload failed: %s", exc)

    if ig_posted:
        lines.append(f"📸 Instagram: {ig_link or 'posted'}")
    elif ig_error:
        lines.append(f"📸 Instagram: ❌ {ig_error}")
    else:
        lines.append("📸 Instagram: not configured (skipped)")

    if config.INSTAGRAM_ENABLED and config.POST_STORY:
        lines.append(f"🟣 Story: {story_status}")

    if yt_link:
        lines.append(f"▶️ YouTube: {yt_link}")
    elif yt_error:
        lines.append(f"▶️ YouTube: ❌ {yt_error}")
    else:
        lines.append("▶️ YouTube: not configured (skipped)")

    lines.append(f"\n📝 Caption:\n{job.caption}")
    await _notify(job.chat_id, "\n".join(lines))
