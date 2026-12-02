"""Small ffmpeg/ffprobe helpers."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def duration(path: Path) -> float:
    """Return clip duration in seconds (0.0 on failure)."""
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return float(out.stdout.strip() or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def extract_frames(video: Path, workdir: Path, count: int = 3) -> list[Path]:
    """Grab a few stills spread across the clip for AI/OCR analysis."""
    dur = duration(video) or 6.0
    fractions = [0.08, 0.35, 0.65, 0.9][:count]
    frames: list[Path] = []
    for i, frac in enumerate(fractions):
        out = workdir / f"frame{i}.jpg"
        try:
            _run(
                [
                    "ffmpeg",
                    "-y",
                    "-ss",
                    f"{max(0.1, dur * frac):.2f}",
                    "-i",
                    str(video),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=640:-2",
                    str(out),
                ],
                timeout=45,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("frame extract failed: %s", exc)
            continue
        if out.exists() and out.stat().st_size > 0:
            frames.append(out)
    return frames


def _streams(path: Path) -> list[dict]:
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return json.loads(out.stdout or "{}").get("streams", [])
    except Exception:  # noqa: BLE001
        return []


def ensure_compatible(src: Path, workdir: Path) -> Path:
    """Make sure the clip is H.264/AAC MP4, which Instagram and YouTube require.

    Returns the original file when it is already compatible, otherwise a
    transcoded copy (same content, no cropping).
    """
    streams = _streams(src)
    video_codec = next(
        (s.get("codec_name") for s in streams if s.get("codec_type") == "video"), None
    )
    audio_codec = next(
        (s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None
    )
    if (
        src.suffix.lower() == ".mp4"
        and video_codec == "h264"
        and audio_codec in ("aac", None)
    ):
        return src

    dst = workdir / "publish.mp4"
    log.info("transcoding %s (%s/%s) -> H.264/AAC", src.name, video_codec, audio_codec)
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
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
        ],
        timeout=900,
    )
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    log.warning("transcode failed, using original clip")
    return src


def pad_to_vertical(src: Path, dst: Path, width: int = 1080, height: int = 1920) -> Path:
    """Letterbox a clip to 9:16 for Instagram Stories (no cropping of content)."""
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1"
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-t",
            "59",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "26",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(dst),
        ],
        timeout=300,
    )
    return dst
