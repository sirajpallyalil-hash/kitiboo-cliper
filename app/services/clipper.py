"""Find short, likely-viral moments in a long YouTube video.

Uses YouTube's free "most replayed" heatmap to rank moments, so no AI or GPU
is needed. Only the chosen sections are downloaded.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import yt_dlp
from yt_dlp.utils import download_range_func

from .. import config
from . import downloader

log = logging.getLogger(__name__)

CLIP_SECONDS = 55
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class ClipError(RuntimeError):
    pass


def _mmss(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


def mmss(seconds: float) -> str:
    return _mmss(seconds)


def _base_opts() -> dict:
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "http_headers": {"User-Agent": UA},
    }


def _extract(
    url: str,
    download: bool = False,
    extra: dict | None = None,
    progress=None,
) -> dict:
    """Extract info (optionally downloading) trying several YouTube clients."""
    opts = _base_opts()
    if extra:
        opts.update(extra)
    if progress:
        opts["progress_hooks"] = [progress]
    cookie, cookie_is_temp = downloader.cookiefile()
    if cookie:
        opts["cookiefile"] = cookie

    errors: list[Exception] = []
    try:
        for attempt in downloader.attempt_options(opts, url):
            client = (
                (attempt.get("extractor_args") or {})
                .get("youtube", {})
                .get("player_client")
            )
            try:
                with yt_dlp.YoutubeDL(attempt) as ydl:
                    info = ydl.extract_info(url, download=download)
                if client:
                    log.info("clip: works with client=%s", client)
                return info
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                log.warning("clip attempt client=%s failed: %s", client or "default", exc)
        raise ClipError(downloader.friendly_error(errors))
    finally:
        if cookie and cookie_is_temp:
            Path(cookie).unlink(missing_ok=True)


def analyze(url: str, count: int = 5) -> dict:
    """Return metadata plus ranked candidate windows (start/end seconds)."""
    info = _extract(url, download=False)

    duration = float(info.get("duration") or 0)
    if duration and duration < 70:
        raise ClipError(
            "That video is already about a minute long — just send the link normally."
        )

    candidates = (
        _from_heatmap(info, duration, count)
        or _from_chapters(info, duration, count)
        or _evenly(duration, count)
    )
    if not candidates:
        raise ClipError("Couldn't find any candidate moments in that video.")

    return {
        "title": (info.get("title") or "").strip(),
        "uploader": (info.get("uploader") or "").strip(),
        "duration": duration,
        "url": info.get("webpage_url") or url,
        "candidates": candidates,
    }


def _from_heatmap(info: dict, duration: float, count: int) -> list[dict]:
    heatmap = [h for h in (info.get("heatmap") or []) if h.get("value") is not None]
    if not heatmap:
        return []

    ordered = sorted(heatmap, key=lambda h: float(h.get("value") or 0), reverse=True)
    chosen: list[dict] = []
    for hot in ordered:
        mid = (float(hot["start_time"]) + float(hot["end_time"])) / 2
        if duration and not (duration * 0.04 <= mid <= duration * 0.96):
            continue
        if any(abs(mid - c["mid"]) < CLIP_SECONDS + 2 for c in chosen):
            continue

        start = max(0.0, mid - CLIP_SECONDS / 2)
        end = min(duration or start + CLIP_SECONDS, start + CLIP_SECONDS)
        if end - start < 10:
            continue

        values = [
            float(x.get("value") or 0)
            for x in heatmap
            if float(x["end_time"]) > start and float(x["start_time"]) < end
        ]
        score = round(100 * (sum(values) / len(values))) if values else 0
        chosen.append(
            {
                "start": round(start, 1),
                "end": round(end, 1),
                "mid": mid,
                "score": max(1, min(99, score)),
                "reason": "most replayed",
            }
        )
        if len(chosen) >= count:
            break
    return chosen


def _from_chapters(info: dict, duration: float, count: int) -> list[dict]:
    out: list[dict] = []
    for chapter in info.get("chapters") or []:
        start = float(chapter.get("start_time") or 0)
        end = float(chapter.get("end_time") or 0)
        if end - start < 12:
            continue
        if end - start > CLIP_SECONDS:
            end = start + CLIP_SECONDS
        out.append(
            {
                "start": round(start, 1),
                "end": round(end, 1),
                "mid": (start + end) / 2,
                "score": None,
                "reason": (chapter.get("title") or "chapter")[:50],
            }
        )
        if len(out) >= count:
            break
    return out


def _evenly(duration: float, count: int) -> list[dict]:
    if not duration:
        return []
    step = duration / (count + 1)
    out: list[dict] = []
    for i in range(1, count + 1):
        mid = step * i
        start = max(0.0, mid - CLIP_SECONDS / 2)
        end = min(duration, start + CLIP_SECONDS)
        out.append(
            {
                "start": round(start, 1),
                "end": round(end, 1),
                "mid": mid,
                "score": None,
                "reason": "suggested",
            }
        )
    return out


def download_clip(
    url: str, workdir: Path, start: float, end: float, progress=None
) -> Path:
    """Download just [start, end] seconds of the video."""
    workdir.mkdir(parents=True, exist_ok=True)
    stem = f"clip_{int(start)}"
    extra = {
        "outtmpl": str(workdir / f"{stem}.%(ext)s"),
        # 720p keeps previews small enough for Telegram and fast to fetch.
        "format": "b[height<=720][ext=mp4]/bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "retries": 1,
        "download_ranges": download_range_func(None, [(start, end)]),
        "force_keyframes_at_cuts": True,
        "max_filesize": config.MAX_VIDEO_MB * 1024 * 1024,
    }
    try:
        _extract(url, download=True, extra=extra, progress=progress)
    except ClipError:
        # Some streams (e.g. the 360p fallback client) crash ffmpeg when it is
        # forced to cut on keyframes. Retry with a plain cut instead.
        retry = dict(extra)
        retry["force_keyframes_at_cuts"] = False
        try:
            _extract(url, download=True, extra=retry, progress=progress)
        except ClipError as exc:
            raise ClipError(f"could not download that section: {exc}") from exc

    files = [p for p in workdir.glob(f"{stem}.*") if p.is_file()]
    if not files:
        raise ClipError("no video file was produced for that section")
    return max(files, key=lambda p: p.stat().st_size)


def to_vertical(src: Path, dst: Path, width: int = 720, height: int = 1280) -> Path:
    """Fit a landscape clip into 9:16 with a blurred background (keeps all content)."""
    vf = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=20:2[bg];"
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-filter_complex",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    try:
        subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=900
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("vertical conversion failed: %s", exc)
        return src
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    log.warning("vertical conversion produced no file, using original")
    return src
