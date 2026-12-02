"""Telegram bot: receive a link, prepare it, ask for a time, then schedule."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import httpx

from . import config, scheduler
from .services import caption as caption_svc
from .services import downloader, video
from .timeparse import parse_when, pretty

log = logging.getLogger(__name__)

API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
URL_RE = re.compile(r"https?://[^\s]+")

# chat_id -> prepared clip waiting for a time
_pending: dict[int, dict] = {}

HELP = (
    "🐱 Kitiboo Cliper\n\n"
    "1. Send a video link (Instagram, TikTok, YouTube or Facebook).\n"
    "2. I download it and ask you for the YouTube title.\n"
    "3. Tell me the time to post, e.g. 6pm, 18:30, or 'tomorrow 9am'.\n"
    "4. I post it as an Instagram Reel (+ Story) and a YouTube Short.\n\n"
    "The caption is the fixed one from app/fixed_caption.txt.\n\n"
    "Commands:\n"
    "/status – what is connected\n"
    "/scheduled – show upcoming posts\n"
    "/cancel – cancel the clip waiting for a title or time\n"
    "/clearschedule – delete all scheduled posts\n"
    "/help – this message"
)


# --------------------------------------------------------------------------
# auth
# --------------------------------------------------------------------------
def _allowed(user: dict) -> bool:
    user_id = user.get("id")
    username = (user.get("username") or "").lower()
    if config.TELEGRAM_ALLOWED_USER_ID and user_id == config.TELEGRAM_ALLOWED_USER_ID:
        return True
    if config.TELEGRAM_ALLOWED_USERNAME and username == config.TELEGRAM_ALLOWED_USERNAME.lower():
        return True
    return False


# --------------------------------------------------------------------------
# telegram plumbing
# --------------------------------------------------------------------------
async def _send(client: httpx.AsyncClient, chat_id: int, text: str) -> None:
    try:
        await client.post(
            f"{API}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text[:4000],
                "disable_web_page_preview": True,
            },
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("sendMessage failed: %s", exc)


# --------------------------------------------------------------------------
# media / cleanup
# --------------------------------------------------------------------------
def _serve(src: Path, suffix: str | None = None) -> tuple[Path, str]:
    name = f"{uuid.uuid4().hex}{suffix or src.suffix or '.mp4'}"
    dest = config.MEDIA_DIR / name
    config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest, f"{config.PUBLIC_BASE_URL}/media/{name}"


def _cleanup_pending(p: dict | None) -> None:
    if not p:
        return
    for key in ("reel_file", "story_file"):
        path = p.get(key)
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    workdir = p.get("workdir")
    if workdir:
        shutil.rmtree(workdir, ignore_errors=True)


# --------------------------------------------------------------------------
# prepare + schedule
# --------------------------------------------------------------------------
async def _slow_notice(client: httpx.AsyncClient, chat_id: int) -> None:
    try:
        await asyncio.sleep(60)
        await _send(
            client,
            chat_id,
            "⏳ Still working on it — some links take a while. Hang tight…",
        )
    except asyncio.CancelledError:
        pass


async def _prepare(client: httpx.AsyncClient, chat_id: int, url: str) -> None:
    workdir = config.WORK_DIR / uuid.uuid4().hex
    reminder = asyncio.create_task(_slow_notice(client, chat_id))
    try:
        await _send(client, chat_id, "⏳ Downloading the clip…")
        try:
            meta = await asyncio.wait_for(
                asyncio.to_thread(downloader.download, url, workdir),
                timeout=config.DOWNLOAD_TIMEOUT,
            )
        except asyncio.TimeoutError as exc:
            raise downloader.DownloadError(
                f"Download timed out after {config.DOWNLOAD_TIMEOUT}s. Instagram often "
                "blocks server downloads — try a TikTok/YouTube link, or set COOKIES_B64."
            ) from exc
        log.info("downloaded %s", meta["path"])

        await _send(client, chat_id, "🎬 Downloaded.")
        src = Path(meta["path"])
        cap = caption_svc.fixed_only(meta)

        if config.INSTAGRAM_ENABLED and not config.PUBLIC_BASE_URL:
            await _send(
                client,
                chat_id,
                "⚠️ PUBLIC_BASE_URL is not set, so Instagram can't fetch the video. "
                "Set it in the environment and try again.",
            )
            return

        reel_file, reel_url = _serve(src)

        story_file: Path | None = None
        story_url: str | None = None
        if config.INSTAGRAM_ENABLED and config.POST_STORY:
            try:
                story_path = workdir / "story.mp4"
                await asyncio.to_thread(video.pad_to_vertical, src, story_path)
                story_file, story_url = _serve(story_path, ".mp4")
            except Exception as exc:  # noqa: BLE001
                log.warning("story prep failed: %s", exc)

        default_title = (meta.get("title") or "").strip()[:100] or "Kitiboo 😺"

        prepared = {
            "state": "awaiting_title",
            "chat_id": chat_id,
            "workdir": str(workdir),
            "reel_file": str(reel_file),
            "reel_url": reel_url,
            "story_file": str(story_file) if story_file else None,
            "story_url": story_url,
            "caption": cap["full"],
            "title": "",
            "default_title": default_title,
            "hashtags": cap["hashtags"],
            "source_url": url,
        }
        _pending[chat_id] = prepared

        await _send(
            client,
            chat_id,
            "✅ Clip downloaded and ready.\n\n"
            "🏷️ Send me the title for the YouTube Short.\n"
            f"Or send /skip to use: {default_title}",
        )

    except downloader.DownloadError as exc:
        _pending.pop(chat_id, None)
        _cleanup_pending({"workdir": str(workdir)})
        await _send(client, chat_id, f"❌ Couldn't download that link:\n{exc}")
    except Exception as exc:  # noqa: BLE001
        log.exception("prepare failed")
        _pending.pop(chat_id, None)
        _cleanup_pending({"workdir": str(workdir)})
        await _send(client, chat_id, f"❌ Something went wrong while preparing:\n{exc}")
    finally:
        reminder.cancel()


async def _schedule(
    client: httpx.AsyncClient, chat_id: int, when: datetime, prepared: dict
) -> None:
    job = scheduler.Job(
        id=uuid.uuid4().hex,
        chat_id=chat_id,
        run_at=when.isoformat(),
        reel_url=prepared["reel_url"],
        reel_file=prepared["reel_file"],
        caption=prepared["caption"],
        title=prepared["title"],
        hashtags=prepared["hashtags"],
        story_url=prepared.get("story_url"),
        story_file=prepared.get("story_file"),
        source_url=prepared.get("source_url", ""),
        workdir=prepared.get("workdir"),
    )
    scheduler.add(job)
    await _send(
        client,
        chat_id,
        f"🗓️ Scheduled for {pretty(when)} ({config.TIMEZONE}).\n"
        "I'll post it automatically. Use /scheduled to see the queue.",
    )


# --------------------------------------------------------------------------
# main loop
# --------------------------------------------------------------------------
async def run_bot() -> None:
    log.info("Telegram bot starting (timezone=%s)", config.TIMEZONE)
    offset = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(75, connect=10)) as client:
        while True:
            try:
                resp = await client.get(
                    f"{API}/getUpdates",
                    params={"offset": offset, "timeout": 50, "allowed_updates": '["message"]'},
                )
                data = resp.json()
                if not data.get("ok"):
                    log.error("getUpdates error: %s", data)
                    await asyncio.sleep(10)
                    continue

                for update in data.get("result", []):
                    offset = update["update_id"] + 1
                    message = update.get("message") or {}
                    chat_id = (message.get("chat") or {}).get("id")
                    user = message.get("from") or {}
                    text = (message.get("text") or "").strip()
                    if not chat_id or not text:
                        continue

                    if not _allowed(user):
                        await _send(
                            client,
                            chat_id,
                            "⛔ Not authorised. Set TELEGRAM_ALLOWED_USER_ID "
                            "or TELEGRAM_ALLOWED_USERNAME.",
                        )
                        continue

                    low = text.lower().strip()

                    if low in {"/start", "/help"}:
                        await _send(client, chat_id, HELP)
                        continue

                    if low == "/cancel":
                        pending = _pending.pop(chat_id, None)
                        if pending:
                            _cleanup_pending(pending)
                            await _send(client, chat_id, "🛑 Cancelled the pending clip.")
                        else:
                            await _send(client, chat_id, "Nothing is waiting for a time.")
                        continue

                    if low == "/status":
                        await _send(
                            client,
                            chat_id,
                            "⚙️ Status\n"
                            "Telegram: ✅\n"
                            f"Instagram: {'✅ Reel + Story' if config.INSTAGRAM_ENABLED else '❌ not configured'}\n"
                            f"YouTube: {'✅ Shorts' if config.YOUTUBE_ENABLED else '❌ not configured'}\n"
                            f"Story after Reel: {'on' if config.POST_STORY else 'off'}\n"
                            f"Timezone: {config.TIMEZONE}\n"
                            f"Dry run: {config.DRY_RUN}",
                        )
                        continue

                    if low == "/scheduled":
                        jobs = scheduler.upcoming(chat_id)
                        if not jobs:
                            await _send(client, chat_id, "Nothing scheduled.")
                        else:
                            lines = ["🗓️ Upcoming posts:"]
                            for job in jobs[:20]:
                                dt = datetime.fromisoformat(job.run_at)
                                lines.append(f"• {pretty(dt)} — {job.title or 'clip'}")
                            await _send(client, chat_id, "\n".join(lines))
                        continue

                    if low == "/clearschedule":
                        removed = scheduler.clear(chat_id)
                        await _send(
                            client,
                            chat_id,
                            f"🗑️ Removed {len(removed)} scheduled post(s).",
                        )
                        continue

                    urls = URL_RE.findall(text)

                    if urls:
                        old = _pending.pop(chat_id, None)
                        if old:
                            _cleanup_pending(old)
                        _pending[chat_id] = {"state": "preparing", "chat_id": chat_id}
                        url = urls[0].rstrip(").,]>")
                        asyncio.create_task(_prepare(client, chat_id, url))
                        continue

                    # A time (or other text) while a clip is waiting.
                    pending = _pending.get(chat_id)
                    if pending:
                        if pending.get("state") == "preparing":
                            pending["early_time"] = text
                            await _send(
                                client,
                                chat_id,
                                "Got it — I'll schedule it for that time as soon as "
                                "the clip finishes downloading.",
                            )
                            continue

                        if pending.get("state") == "awaiting_title":
                            title = pending.get("default_title") or "Kitiboo 😺"
                            if low != "/skip":
                                title = re.sub(r"\s+", " ", text).strip()[:100]
                            pending["title"] = title
                            pending["state"] = "awaiting_time"

                            early = pending.get("early_time")
                            if early:
                                when = parse_when(early, config.TIMEZONE)
                                if when:
                                    _pending.pop(chat_id, None)
                                    await _schedule(client, chat_id, when, pending)
                                    continue

                            await _send(
                                client,
                                chat_id,
                                f"🏷️ Title: {title}\n\n"
                                "What time should I post it?\n"
                                "Examples: 6pm · 18:30 · tomorrow 9am",
                            )
                            continue

                        when = parse_when(text, config.TIMEZONE)
                        if not when:
                            await _send(
                                client,
                                chat_id,
                                "I couldn't read that time. Try: 6pm, 18:30, "
                                "or 'tomorrow 9am'.",
                            )
                            continue

                        _pending.pop(chat_id, None)
                        await _schedule(client, chat_id, when, pending)
                        continue

                    await _send(
                        client,
                        chat_id,
                        "Send me a video link, or /help to see how it works.",
                    )

            except asyncio.CancelledError:
                log.info("Telegram bot stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("poll error: %s", exc)
                await asyncio.sleep(5)
