"""Telegram bot: receive a link, prepare it, ask for a time, then schedule."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

from . import config, scheduler
from .services import caption as caption_svc
from .services import clipper, downloader, video
from .timeparse import parse_when, pretty

log = logging.getLogger(__name__)

API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
URL_RE = re.compile(r"https?://[^\s]+")

# chat_id -> prepared clip waiting for a time
_pending: dict[int, dict] = {}

# chat_id -> candidate clips from /clip waiting for the user to pick one
_clip_choices: dict[int, dict] = {}

HELP = (
    "🐱 Kitiboo Cliper\n\n"
    "1. Send a video link (Instagram, TikTok, YouTube or Facebook).\n"
    "   Long YouTube video? Send /clip <link> to split it into the most\n"
    "   replayed 1-minute moments and pick one.\n"
    "2. I download it and ask you for the YouTube title.\n"
    "3. Tell me the time to post, e.g. 6pm, 18:30, or 'tomorrow 9am'.\n"
    "4. I post it as an Instagram Reel (+ Story) and a YouTube Short.\n\n"
    "The caption is the fixed one from app/fixed_caption.txt.\n\n"
    "YouTube says \"not a bot\"? Send me your cookies.txt file as a document.\n\n"
    "Commands:\n"
    "/clip <link> – find the best 1-min moments in a long video\n"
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
async def _send(client: httpx.AsyncClient, chat_id: int, text: str) -> int | None:
    """Send a message and return its message_id (so it can be edited later)."""
    try:
        resp = await client.post(
            f"{API}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text[:4000],
                "disable_web_page_preview": True,
            },
        )
        data = resp.json()
        if data.get("ok"):
            return (data.get("result") or {}).get("message_id")
    except Exception as exc:  # noqa: BLE001
        log.warning("sendMessage failed: %s", exc)
    return None


async def _edit(
    client: httpx.AsyncClient, chat_id: int, message_id: int, text: str
) -> None:
    try:
        await client.post(
            f"{API}/editMessageText",
            json={
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text[:4000],
                "disable_web_page_preview": True,
            },
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("editMessageText failed: %s", exc)


def _bar(pct: int) -> str:
    pct = max(0, min(100, int(pct)))
    filled = pct // 10
    return "█" * filled + "░" * (10 - filled)


def _progress_text(title: str, pct: int, tail: str = "") -> str:
    return f"{title}\n{_bar(pct)} {max(0, min(100, int(pct)))}%{tail}"


class _LiveProgress:
    """Live download percentage in one Telegram message (throttled edits).

    yt-dlp calls the hook from a worker thread, so edits are scheduled back
    onto the bot's asyncio loop.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        chat_id: int,
        message_id: int,
        title: str,
    ) -> None:
        self._client = client
        self._chat_id = chat_id
        self._message_id = message_id
        self._title = title
        self._loop = asyncio.get_running_loop()
        self._last = 0.0

    def _push(self, text: str) -> None:
        future = asyncio.run_coroutine_threadsafe(
            _edit(self._client, self._chat_id, self._message_id, text), self._loop
        )

        def _ignore(fut) -> None:  # noqa: ANN001
            try:
                fut.exception()
            except Exception:  # noqa: BLE001
                pass

        future.add_done_callback(_ignore)

    def update(self, pct: int, tail: str = "", force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last < 2.0:
            return
        self._last = now
        self._push(_progress_text(self._title, pct, tail))

    def hook(self):
        def callback(data: dict) -> None:
            if data.get("status") != "downloading":
                return
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            done = data.get("downloaded_bytes") or 0
            if not total:
                return
            pct = int(done * 100 / total)
            tail = ""
            speed = data.get("speed")
            if speed:
                tail += f" · {speed / 1048576:.1f} MB/s"
            eta = data.get("eta")
            if eta:
                tail += f" · {int(eta)}s left"
            self.update(pct, tail)

        return callback

    def finish(self, text: str | None = None) -> None:
        self._push(text or _progress_text(self._title, 100, " ✅"))


# --------------------------------------------------------------------------
# media / cleanup
# --------------------------------------------------------------------------
def _serve(src: Path, suffix: str | None = None) -> tuple[Path, str]:
    name = f"{uuid.uuid4().hex}{suffix or src.suffix or '.mp4'}"
    dest = config.MEDIA_DIR / name
    config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest, f"{config.PUBLIC_BASE_URL}/media/{name}"


async def _send_video(
    client: httpx.AsyncClient, chat_id: int, path: str | Path, caption: str
) -> None:
    """Send a short preview clip to Telegram (falls back to a text note)."""
    path = Path(path)
    try:
        with path.open("rb") as fh:
            resp = await client.post(
                f"{API}/sendVideo",
                data={
                    "chat_id": chat_id,
                    "caption": caption[:1000],
                    "supports_streaming": "true",
                },
                files={"video": (path.name, fh, "video/mp4")},
                timeout=300,
            )
        if resp.status_code != 200:
            log.warning("sendVideo failed: %s", resp.text[:200])
            await _send(client, chat_id, f"🎬 {caption}")
    except Exception as exc:  # noqa: BLE001
        log.warning("sendVideo error: %s", exc)
        await _send(client, chat_id, f"🎬 {caption}")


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
    progress: _LiveProgress | None = None
    try:
        msg_id = await _send(
            client, chat_id, _progress_text("⏳ Downloading the clip…", 0)
        )
        progress = (
            _LiveProgress(client, chat_id, msg_id, "⏳ Downloading the clip…")
            if msg_id
            else None
        )
        try:
            meta = await asyncio.wait_for(
                asyncio.to_thread(
                    downloader.download,
                    url,
                    workdir,
                    progress.hook() if progress else None,
                ),
                timeout=config.DOWNLOAD_TIMEOUT,
            )
        except asyncio.TimeoutError as exc:
            if progress:
                progress.finish("❌ Download timed out.")
            raise downloader.DownloadError(
                f"Download timed out after {config.DOWNLOAD_TIMEOUT}s. Instagram often "
                "blocks server downloads — try a TikTok/YouTube link, or set COOKIES_B64."
            ) from exc
        log.info("downloaded %s", meta["path"])

        if progress:
            progress.finish("✅ Download complete.")
        if meta.get("client") == "android_vr":
            await _send(
                client,
                chat_id,
                "ℹ️ YouTube blocked the server, so I used its fallback stream (360p).\n"
                "Send me a cookies.txt file if you want full quality.",
            )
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
        if progress:
            progress.finish("❌ Download failed.")
        _pending.pop(chat_id, None)
        _cleanup_pending({"workdir": str(workdir)})
        await _send(client, chat_id, f"❌ Couldn't download that link:\n{exc}")
    except Exception as exc:  # noqa: BLE001
        if progress:
            progress.finish("❌ Download failed.")
        log.exception("prepare failed")
        _pending.pop(chat_id, None)
        _cleanup_pending({"workdir": str(workdir)})
        await _send(client, chat_id, f"❌ Something went wrong while preparing:\n{exc}")
    finally:
        reminder.cancel()


async def _prepare_clips(
    client: httpx.AsyncClient, chat_id: int, url: str
) -> None:
    reminder = asyncio.create_task(_slow_notice(client, chat_id))
    workdir = config.WORK_DIR / uuid.uuid4().hex
    try:
        await _send(
            client,
            chat_id,
            "🔎 Analyzing the video for the most replayed moments…",
        )
        info = await asyncio.wait_for(
            asyncio.to_thread(clipper.analyze, url, 5), timeout=180
        )
        candidates = info["candidates"]
        await _send(
            client,
            chat_id,
            f"Found {len(candidates)} candidates. Downloading previews — "
            "this can take a few minutes…",
        )

        results: list[dict] = []
        total = len(candidates)
        for number, cand in enumerate(candidates, 1):
            title = f"⬇️ Downloading preview {number}/{total}"
            clip_msg = await _send(client, chat_id, _progress_text(title, 0))
            progress = (
                _LiveProgress(client, chat_id, clip_msg, title) if clip_msg else None
            )
            try:
                path = await asyncio.wait_for(
                    asyncio.to_thread(
                        clipper.download_clip,
                        url,
                        workdir,
                        cand["start"],
                        cand["end"],
                        progress.hook() if progress else None,
                    ),
                    timeout=config.DOWNLOAD_TIMEOUT,
                )
            except Exception as exc:  # noqa: BLE001
                if progress:
                    progress.finish(f"❌ Preview {number}/{total} failed")
                log.warning("clip %s failed: %s", number, exc)
                continue
            if progress:
                progress.finish(f"✅ Preview {number}/{total} ready")
            served, served_url = _serve(path, ".mp4")
            if cand.get("score") is not None:
                label = f"Clip {number} · {cand['score']}% most-replayed"
            else:
                label = f"Clip {number} · {cand.get('reason') or 'suggested'}"
            label += (
                f" · {clipper.mmss(cand['start'])}–{clipper.mmss(cand['end'])}"
            )
            await _send_video(client, chat_id, served, label)
            results.append(
                {
                    "reel_file": str(served),
                    "reel_url": served_url,
                    "label": label,
                }
            )

        if not results:
            await _send(
                client, chat_id, "❌ Couldn't download any previews. Try another link."
            )
            return

        _clip_choices[chat_id] = {
            "url": url,
            "title": info.get("title") or "",
            "workdir": str(workdir),
            "choices": results,
        }
        await _send(
            client,
            chat_id,
            f"Reply with the number of the clip to post (1–{len(results)}).",
        )
    except clipper.ClipError as exc:
        await _send(client, chat_id, f"❌ {exc}")
    except Exception as exc:  # noqa: BLE001
        log.exception("clip preparation failed")
        await _send(client, chat_id, f"❌ Couldn't analyze that video:\n{exc}")
    finally:
        reminder.cancel()


async def _finalize_clip(
    client: httpx.AsyncClient,
    chat_id: int,
    state: dict,
    chosen: dict,
    options: list[dict],
    index: int,
) -> None:
    try:
        await _send(client, chat_id, f"🎬 Preparing {chosen['label']}…")
        src = Path(chosen["reel_file"])
        workdir = Path(state["workdir"])
        out = await asyncio.to_thread(clipper.to_vertical, src, workdir / "vertical.mp4")
        if out != src:
            served, served_url = _serve(out, ".mp4")
            src.unlink(missing_ok=True)
        else:
            served, served_url = src, chosen["reel_url"]

        for i, opt in enumerate(options):
            if i != index:
                try:
                    Path(opt["reel_file"]).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

        story_file = story_url = None
        if config.INSTAGRAM_ENABLED and config.POST_STORY:
            # The clip is already vertical, so the same file works as a Story.
            story_file, story_url = str(served), served_url

        cap = caption_svc.fixed_only({"title": state["title"]})
        prepared = {
            "state": "awaiting_title",
            "chat_id": chat_id,
            "workdir": str(workdir),
            "reel_file": str(served),
            "reel_url": served_url,
            "story_file": story_file,
            "story_url": story_url,
            "caption": cap["full"],
            "title": "",
            "default_title": (state["title"] or "").strip()[:100] or "Kitiboo 😺",
            "hashtags": cap["hashtags"],
            "source_url": state["url"],
        }
        _pending[chat_id] = prepared
        await _send(
            client,
            chat_id,
            f"✅ Selected {chosen['label']}.\n\n"
            "🏷️ Send me the title for the YouTube Short.\n"
            f"Or send /skip to use: {prepared['default_title']}",
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("clip finalize failed")
        await _send(client, chat_id, f"❌ Couldn't prepare that clip:\n{exc}")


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


async def _handle_document(
    client: httpx.AsyncClient, chat_id: int, document: dict
) -> None:
    """Accept a cookies.txt file sent to the bot and store it for downloads."""
    name = (document.get("file_name") or "").lower()
    size = int(document.get("file_size") or 0)
    if size > 2 * 1024 * 1024:
        await _send(
            client, chat_id, "That file is too big — cookies.txt is only a few KB."
        )
        return
    if name and not (name.endswith(".txt") or "cookie" in name):
        await _send(
            client,
            chat_id,
            "Send me a cookies.txt file exported with a browser extension.",
        )
        return

    try:
        meta = (
            await client.get(
                f"{API}/getFile", params={"file_id": document["file_id"]}
            )
        ).json()
        if not meta.get("ok"):
            raise RuntimeError(meta.get("description") or "getFile failed")
        remote = meta["result"]["file_path"]
        resp = await client.get(
            f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}/{remote}"
        )
        raw = resp.content
    except Exception as exc:  # noqa: BLE001
        log.warning("cookie upload failed: %s", exc)
        await _send(client, chat_id, f"❌ Couldn't read that file:\n{exc}")
        return

    if b"Netscape HTTP Cookie File" not in raw and b".youtube.com" not in raw:
        await _send(
            client,
            chat_id,
            "That doesn't look like a cookies.txt file. Export it with the "
            '"Get cookies.txt LOCALLY" extension while signed in to YouTube.',
        )
        return

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.DATA_DIR / "cookies.txt"
    dest.write_bytes(raw)
    log.info("saved YouTube cookies (%s bytes)", len(raw))
    await _send(
        client,
        chat_id,
        "✅ Cookies saved. Send your video link again — YouTube downloads "
        "should work now.",
    )


# --------------------------------------------------------------------------
# main loop
# --------------------------------------------------------------------------
async def run_bot() -> None:
    log.info("Telegram bot starting (timezone=%s)", config.TIMEZONE)
    offset = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(75, connect=10)) as client:
        # Show these in Telegram's "/" command menu.
        try:
            await client.post(
                f"{API}/setMyCommands",
                json={
                    "commands": [
                        {
                            "command": "clip",
                            "description": "Find viral 1-min clips in a long YouTube video",
                        },
                        {"command": "status", "description": "What is connected"},
                        {"command": "scheduled", "description": "Upcoming posts"},
                        {"command": "cancel", "description": "Cancel the pending clip"},
                        {
                            "command": "clearschedule",
                            "description": "Delete all scheduled posts",
                        },
                        {"command": "help", "description": "How it works"},
                    ]
                },
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("setMyCommands failed: %s", exc)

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
                    if not chat_id:
                        continue

                    if not _allowed(user):
                        await _send(
                            client,
                            chat_id,
                            "⛔ Not authorised. Set TELEGRAM_ALLOWED_USER_ID "
                            "or TELEGRAM_ALLOWED_USERNAME.",
                        )
                        continue

                    document = message.get("document")
                    if document:
                        await _handle_document(client, chat_id, document)
                        continue

                    text = (message.get("text") or "").strip()
                    if not text:
                        continue

                    low = text.lower().strip()

                    if low in {"/start", "/help"}:
                        await _send(client, chat_id, HELP)
                        continue

                    if low == "/cancel":
                        pending = _pending.pop(chat_id, None)
                        choices = _clip_choices.pop(chat_id, None)
                        if pending:
                            _cleanup_pending(pending)
                        if choices:
                            for opt in choices.get("choices", []):
                                try:
                                    Path(opt["reel_file"]).unlink(missing_ok=True)
                                except Exception:  # noqa: BLE001
                                    pass
                        if pending or choices:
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
                            f"YouTube cookies: {'✅ saved' if (config.DATA_DIR / 'cookies.txt').exists() else '❌ send cookies.txt to fix blocks'}\n"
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

                    if low.startswith("/clip"):
                        match = URL_RE.search(text)
                        if not match:
                            await _send(
                                client,
                                chat_id,
                                "Send it like this:\n"
                                "/clip https://www.youtube.com/watch?v=...",
                            )
                            continue
                        old = _pending.pop(chat_id, None)
                        if old:
                            _cleanup_pending(old)
                        stale = _clip_choices.pop(chat_id, None)
                        if stale:
                            for opt in stale.get("choices", []):
                                try:
                                    Path(opt["reel_file"]).unlink(missing_ok=True)
                                except Exception:  # noqa: BLE001
                                    pass
                        asyncio.create_task(
                            _prepare_clips(
                                client, chat_id, match.group(0).rstrip(").,]")
                            )
                        )
                        continue

                    # Picking a preview from /clip.
                    state = _clip_choices.get(chat_id)
                    if state and low.isdigit():
                        index = int(low) - 1
                        options = state["choices"]
                        if not 0 <= index < len(options):
                            await _send(
                                client,
                                chat_id,
                                f"Pick a number from 1 to {len(options)}.",
                            )
                            continue
                        _clip_choices.pop(chat_id, None)
                        asyncio.create_task(
                            _finalize_clip(
                                client, chat_id, state, options[index], options, index
                            )
                        )
                        continue

                    urls = URL_RE.findall(text)

                    if urls:
                        old = _pending.pop(chat_id, None)
                        if old:
                            _cleanup_pending(old)
                        stale = _clip_choices.pop(chat_id, None)
                        if stale:
                            for opt in stale.get("choices", []):
                                try:
                                    Path(opt["reel_file"]).unlink(missing_ok=True)
                                except Exception:  # noqa: BLE001
                                    pass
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
