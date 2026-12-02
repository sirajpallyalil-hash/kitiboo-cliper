"""Download a video from a user-supplied link with yt-dlp."""
from __future__ import annotations

import base64
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

from .. import config

log = logging.getLogger(__name__)


class DownloadError(RuntimeError):
    pass


# YouTube sometimes blocks datacenter IPs ("Sign in to confirm you're not a
# bot"). Only these clients return real video overview streams in practice:
#   default / tv_embedded -> full 1080p (video+audio, merged with ffmpeg)
#   android_vr            -> single 360p file that often skips the web bot check
# The others (ios, mweb, web_safari, web_embedded) return no formats at all,
# so trying them only wastes time and produces "format not available" noise.
YOUTUBE_CLIENTS = (
    "default",
    "tv_embedded",
    "android_vr",
)


def _host_allowed(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return any(host == h or host.endswith("." + h) for h in config.ALLOWED_HOSTS)


def is_youtube(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host == "youtu.be" or host.endswith("youtube.com")


def attempt_options(opts: dict, url: str) -> list[dict]:
    """Return the yt-dlp option dicts to try, in order."""
    if not is_youtube(url):
        return [opts]
    out: list[dict] = []
    for client in YOUTUBE_CLIENTS:
        attempt = dict(opts)
        if client != "default":
            attempt["extractor_args"] = {"youtube": {"player_client": [client]}}
        out.append(attempt)
    return out


def friendly_error(exc: Exception | list | tuple | None) -> str:
    """Turn raw yt-dlp errors into something the bot's owner can act on.

    Accepts one error or the list of every attempt, so a misleading last error
    (e.g. "format not available" from a storyboard-only client) doesn't hide
    the real cause ("sign in to confirm you're not a bot").
    """
    if isinstance(exc, (list, tuple)):
        msgs = [str(e) for e in exc if e]
    else:
        msgs = [str(exc or "")]
    low = " \n ".join(msgs).lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return (
            "YouTube is blocking this server's IP (\"confirm you're not a bot\").\n\n"
            "Fix (one time): export YouTube cookies and upload them to Render —\n"
            "Environment → Secret Files → youtube-cookies.txt, then set\n"
            "COOKIES_FILE=/etc/secrets/youtube-cookies.txt.\n"
            "Or just send the cookies.txt file to me here in Telegram."
        )
    if "requested format is not available" in low:
        return (
            "YouTube only offered unusable formats to this server "
            "(it is rate-limiting the download).\n\n"
            "Add YouTube cookies: send the cookies.txt file to me here in "
            "Telegram, or set COOKIES_FILE on Render."
        )
    if "private video" in low:
        return "That video is private."
    if "video unavailable" in low:
        return "That video is unavailable."
    if "members-only" in low:
        return "That video is members-only."
    return msgs[-1] if msgs else "unknown error"


def cookiefile() -> tuple[str | None, bool]:
    """Return (path, is_temp) for the configured cookies file, if any."""
    # 1) A cookies.txt sent to the bot in Telegram (freshest, easiest to update).
    uploaded = config.DATA_DIR / "cookies.txt"
    if uploaded.exists() and uploaded.stat().st_size > 0:
        return str(uploaded), False
    # 2) A Render secret file, e.g. /etc/secrets/youtube-cookies.txt.
    if config.COOKIES_FILE:
        path = Path(config.COOKIES_FILE)
        if path.exists():
            return str(path), False
        log.warning("COOKIES_FILE not found: %s", path)
    if config.COOKIES_B64:
        try:
            raw = base64.b64decode(config.COOKIES_B64)
            fd, path = tempfile.mkstemp(prefix="cookies-", suffix=".txt")
            with open(fd, "wb") as fh:
                fh.write(raw)
            return path, True
        except Exception as exc:  # noqa: BLE001
            log.warning("could not decode COOKIES_B64: %s", exc)
    return None, False


def download(url: str, workdir: Path, progress=None) -> dict:
    """Download url into workdir. Returns metadata incl. local path."""
    if not _host_allowed(url):
        raise DownloadError(
            "That link isn't from a supported site (Instagram, TikTok, YouTube, Facebook)."
        )

    workdir.mkdir(parents=True, exist_ok=True)
    cookie, cookie_is_temp = cookiefile()

    opts: dict = {
        "outtmpl": str(workdir / "source.%(ext)s"),
        # Prefer a single ready-to-post MP4 (already H.264/AAC) so we can skip
        # the expensive re-encode on Render's slow free CPU.
        "format": "b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 2,
        "extractor_retries": 1,
        "socket_timeout": 20,
        "max_filesize": config.MAX_VIDEO_MB * 1024 * 1024,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0 Safari/537.36"
            )
        },
    }
    if progress:
        opts["progress_hooks"] = [progress]
    if cookie:
        opts["cookiefile"] = cookie

    try:
        log.info("downloading %s", url)
        info = None
        path: Path | None = None
        errors: list[Exception] = []
        used_client: str | None = None
        for attempt in attempt_options(opts, url):
            client = (
                (attempt.get("extractor_args") or {})
                .get("youtube", {})
                .get("player_client")
            )
            try:
                with yt_dlp.YoutubeDL(attempt) as ydl:
                    info = ydl.extract_info(url, download=True)
                    if info.get("_type") == "playlist":
                        info = info["entries"][0]
                    path = Path(ydl.prepare_filename(info))
                used_client = (client or ["default"])[0]
                log.info("downloaded with client=%s", used_client)
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                log.warning("attempt client=%s failed: %s", client or "default", exc)
        if info is None or path is None:
            raise DownloadError(friendly_error(errors))
    except DownloadError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("download failed: %s", exc)
        raise DownloadError(friendly_error(exc)) from exc
    finally:
        if cookie and cookie_is_temp:
            try:
                Path(cookie).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass

    # yt-dlp may have merged into .mp4; resolve the real file.
    if not path.exists():
        candidates = sorted(workdir.glob("source.*"))
        if candidates:
            path = candidates[0]
    if not path.exists():
        raise DownloadError("Download finished but no file was produced.")

    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > config.MAX_VIDEO_MB:
        path.unlink(missing_ok=True)
        raise DownloadError(f"Video is too large ({size_mb:.0f} MB > {config.MAX_VIDEO_MB} MB).")

    return {
        "path": path,
        "title": (info.get("title") or "").strip(),
        "uploader": (info.get("uploader") or info.get("creator") or "").strip(),
        "uploader_id": (info.get("uploader_id") or "").strip(),
        "webpage_url": info.get("webpage_url") or url,
        "duration": info.get("duration") or 0,
        "client": used_client,
    }
