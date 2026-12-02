"""Telegram bot: receive a link, download it, post to Instagram + YouTube."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import uuid
from pathlib import Path

import httpx

from . import config
from .services import caption as caption_svc
from .services import downloader, instagram, video, youtube

log = logging.getLogger(__name__)

API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
URL_RE = re.compile(r"https?://[^\s]+")

HELP = (
    "🐱 *Kitiboo Cliper*\n\n"
    "Send me a video link from Instagram, TikTok, YouTube or Facebook.\n"
    "I'll download it, write a caption, and post it to Instagram (Reel + Story) "
    "and YouTube (Short).\n\n"
    "Commands: /help"
)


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


def _serve(src: Path, suffix: str | None = None) -> tuple[Path, str]:
    """Copy a file into the public media dir and return (path, public_url)."""
    name = f"{uuid.uuid4().hex}{suffix or src.suffix or '.mp4'}"
    dest = config.MEDIA_DIR / name
    config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest, f"{config.PUBLIC_BASE_URL}/media/{name}"


async def _process(client: httpx.AsyncClient, chat_id: int, url: str) -> None:
    workdir = config.WORK_DIR / uuid.uuid4().hex
    served: list[Path] = []

    try:
        await _send(client, chat_id, "⏳ Downloading the clip…")
        try:
            meta = await asyncio.to_thread(downloader.download, url, workdir)
        except downloader.DownloadError as exc:
            await _send(client, chat_id, f"❌ Couldn't download that link:\n{exc}")
            return

        src = Path(meta["path"])
        src = await asyncio.to_thread(video.ensure_compatible, src, workdir)

        await _send(client, chat_id, "✍️ Writing the caption…")
        try:
            cap = await caption_svc.generate(src, meta, workdir)
        except Exception as exc:  # noqa: BLE001
            log.exception("caption generation failed")
            await _send(client, chat_id, f"❌ Caption step failed:\n{exc}")
            return

        if not config.PUBLIC_BASE_URL:
            await _send(
                client,
                chat_id,
                "⚠️ PUBLIC_BASE_URL is not set, so Instagram can't fetch the video. "
                "Set it in your environment and try again.",
            )
            return

        reel_file, reel_url = _serve(src)
        served.append(reel_file)

        await _send(client, chat_id, "📤 Posting to Instagram + YouTube…")

        # --- Instagram Reel -------------------------------------------------
        ig_link: str | None = None
        ig_posted = False
        ig_error: str | None = None
        try:
            media_id = await instagram.publish_reel(reel_url, cap["full"])
            ig_posted = True
            ig_link = await instagram.get_permalink(media_id)
        except Exception as exc:  # noqa: BLE001
            ig_error = str(exc)
            log.warning("instagram reel failed: %s", exc)

        # --- Instagram Story ------------------------------------------------
        story_status = "skipped"
        if config.POST_STORY and not ig_error:
            try:
                story_path = workdir / "story.mp4"
                await asyncio.to_thread(video.pad_to_vertical, src, story_path)
                story_file, story_url = _serve(story_path, ".mp4")
                served.append(story_file)
                await instagram.publish_story(story_url)
                story_status = "posted"
            except Exception as exc:  # noqa: BLE001
                story_status = f"failed ({exc})"
                log.warning("instagram story failed: %s", exc)

        # --- YouTube Short --------------------------------------------------
        yt_link: str | None = None
        yt_error: str | None = None
        try:
            tags = [t.lstrip("#") for t in cap["hashtags"]]
            yt_link = await asyncio.to_thread(
                youtube.upload_short, src, cap["title"], cap["full"], tags
            )
        except Exception as exc:  # noqa: BLE001
            yt_error = str(exc)
            log.warning("youtube upload failed: %s", exc)

        # --- Report ---------------------------------------------------------
        lines = ["✅ Done!"]
        if ig_posted:
            lines.append(f"📸 Instagram: {ig_link or 'posted'}")
        elif ig_error:
            lines.append(f"📸 Instagram: ❌ {ig_error}")
        if config.POST_STORY:
            lines.append(f"🟣 Story: {story_status}")
        if yt_link:
            lines.append(f"▶️ YouTube: {yt_link}")
        elif yt_error:
            lines.append(f"▶️ YouTube: ❌ {yt_error}")
        lines.append(f"\n📝 Caption:\n{cap['full']}")
        await _send(client, chat_id, "\n".join(lines))

    except Exception as exc:  # noqa: BLE001
        log.exception("processing failed")
        await _send(client, chat_id, f"❌ Something went wrong:\n{exc}")
    finally:
        for path in served:
            try:
                path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(workdir, ignore_errors=True)


async def run_bot() -> None:
    """Long-poll Telegram forever."""
    log.info("Telegram bot starting")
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
                    user_id = (message.get("from") or {}).get("id")
                    text = (message.get("text") or "").strip()
                    if not chat_id or not text:
                        continue

                    if (
                        config.TELEGRAM_ALLOWED_USER_ID
                        and user_id != config.TELEGRAM_ALLOWED_USER_ID
                    ):
                        await _send(client, chat_id, "⛔ Not authorised.")
                        continue

                    if text in {"/start", "/help"}:
                        await _send(client, chat_id, HELP)
                        continue

                    urls = URL_RE.findall(text)
                    if not urls:
                        await _send(
                            client,
                            chat_id,
                            "Send me a video link from Instagram, TikTok, YouTube or Facebook.",
                        )
                        continue

                    url = urls[0].rstrip(").,]>")
                    asyncio.create_task(_process(client, chat_id, url))

            except asyncio.CancelledError:
                log.info("Telegram bot stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("poll error: %s", exc)
                await asyncio.sleep(5)
