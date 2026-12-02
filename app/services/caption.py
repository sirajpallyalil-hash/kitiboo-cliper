"""Generate a title, caption and hashtags for a downloaded clip.

Primary path: send a few extracted frames to Gemini (free tier, multimodal).
Fallback path: OCR the on-screen text with Tesseract and build a template caption.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path

import httpx

from .. import config
from . import video

log = logging.getLogger(__name__)

DEFAULT_TAGS = [
    "#catsofinstagram",
    "#catvideos",
    "#funnycats",
    "#catmemes",
    "#catreels",
    "#catlovers",
    "#petsofinstagram",
    "#catlife",
    "#funnyanimals",
    "#catsdaily",
    "#meow",
    "#kitiboo",
]

PROMPT = """You write captions for the cat page Kitiboo (@kitibooo) on Instagram Reels and YouTube Shorts.
Look at the video frames and describe what actually happens in THIS video.
Write:
- "title": a short, punchy hook (max 70 characters).
- "caption": 1-3 short lines that are specific to this clip, funny or relatable, ending with a call to action like "Follow @kitibooo for daily cat fun 🐾".
- "hashtags": 15-20 relevant hashtags (each starting with #, no spaces), always including #kitiboo and #catsofinstagram.
Everything must fit the video you see - never reuse a generic caption.
Reply with ONLY valid JSON using those three keys, no markdown."""

TITLE_PROMPT = """You write YouTube Shorts titles for the cat page Kitiboo.
Look at the video frames and write ONE catchy hook title that makes people want to watch.
Rules: max 70 characters, specific to what happens in this video, no hashtags, no quotes, at most one emoji.
Reply with only the title text."""


# --------------------------------------------------------------------------
# Gemini
# --------------------------------------------------------------------------
async def _gemini_request(parts: list[dict], as_json: bool) -> str | None:
    if not config.GEMINI_API_KEY or not parts:
        return None

    generation: dict = {"temperature": 0.9}
    if as_json:
        generation["responseMimeType"] = "application/json"
    payload = {"contents": [{"parts": parts}], "generationConfig": generation}

    candidates: list[str] = []
    for model in (
        config.GEMINI_MODEL,
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
    ):
        if model and model not in candidates:
            candidates.append(model)

    async with httpx.AsyncClient(timeout=60) as client:
        for model in candidates:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent"
            )
            try:
                resp = await client.post(
                    url, params={"key": config.GEMINI_API_KEY}, json=payload
                )
                if resp.status_code in (400, 404):
                    log.warning("gemini model %s unavailable (%s)", model, resp.status_code)
                    continue
                resp.raise_for_status()
                data = resp.json()
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except Exception as exc:  # noqa: BLE001
                log.warning("gemini model %s failed: %s", model, exc)
                continue
    return None


def _frame_parts(frames: list[Path], meta: dict, instruction: str) -> list[dict]:
    parts: list[dict] = [{"text": instruction}]
    context = (meta.get("title") or "").strip()
    if context:
        parts.append({"text": f"Original clip title (may help): {context}"})
    for frame in frames:
        parts.append(
            {
                "inline_data": {
                    "mime_type": "image/jpeg",
                    "data": base64.b64encode(frame.read_bytes()).decode("ascii"),
                }
            }
        )
    return parts


async def _gemini(frames: list[Path], meta: dict) -> str | None:
    return await _gemini_request(_frame_parts(frames, meta, PROMPT), as_json=True)


async def _gemini_title(frames: list[Path], meta: dict) -> str | None:
    raw = await _gemini_request(_frame_parts(frames, meta, TITLE_PROMPT), as_json=False)
    if not raw:
        return None
    line = raw.strip().strip('"').strip("'").splitlines()[0].strip()
    line = re.sub(r"\s+", " ", line)
    return line[:90] or None


# --------------------------------------------------------------------------
# OCR fallback
# --------------------------------------------------------------------------
def _ocr(frames: list[Path]) -> str:
    try:
        import pytesseract
        from PIL import Image

        chunks: list[str] = []
        for frame in frames:
            try:
                chunks.append(pytesseract.image_to_string(Image.open(frame)))
            except Exception:  # noqa: BLE001
                continue
        text = " ".join(chunks)
        return re.sub(r"\s+", " ", text).strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("ocr unavailable: %s", exc)
        return ""


# --------------------------------------------------------------------------
# Parsing / assembly
# --------------------------------------------------------------------------
def _clean_tags(tags: object) -> list[str]:
    result: list[str] = []
    if not isinstance(tags, list):
        return result[:18]
    for tag in tags:
        if not isinstance(tag, str):
            continue
        tag = tag.strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = "#" + tag.lstrip("#")
        tag = re.sub(r"\s+", "", tag)
        if tag not in result:
            result.append(tag)
        if len(result) >= 18:
            break
    return result


def _fallback(frames: list[Path], meta: dict) -> dict:
    ocr = _ocr(frames)
    hook = ""
    if ocr:
        # Prefer a printable line of on-screen text as the hook.
        first = re.split(r"(?<=[.!?])\s+", ocr)[0]
        hook = first[:90].strip()
    if not hook and meta.get("title"):
        hook = meta["title"][:90]
    if not hook:
        hook = "This cat just made my whole day 😂"
    caption = f"{hook}\n\nWhich one is your favourite? Drop a 🐾 below!"
    return {"title": hook[:70], "caption": caption, "hashtags": DEFAULT_TAGS}


def _parse(raw: str | None, frames: list[Path], meta: dict) -> dict:
    if not raw:
        return _fallback(frames, meta)
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        log.warning("gemini returned non-JSON; using fallback")
        return _fallback(frames, meta)

    title = str(data.get("title") or "").strip()[:70]
    caption = str(data.get("caption") or "").strip()
    hashtags = _clean_tags(data.get("hashtags"))
    if not caption:
        return _fallback(frames, meta)
    if not hashtags:
        hashtags = DEFAULT_TAGS
    if not title:
        title = caption.split("\n")[0][:70]
    return {"title": title, "caption": caption, "hashtags": hashtags}


def _credit(meta: dict) -> str:
    handle = (meta.get("uploader") or "").strip()
    if handle:
        handle = handle if handle.startswith("@") else f"@{handle}"
        return f"🎥 Clip: {handle} (DM for credit/removal)"
    return ""


def _read_fixed() -> str:
    """Return the fixed caption text, or "" if it can't be read."""
    try:
        return config.FIXED_CAPTION_FILE.read_text(encoding="utf-8").strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("fixed caption unavailable: %s", exc)
        return ""


def _tag_list(text: str) -> list[str]:
    return _clean_tags(re.findall(r"#\w+", text))


def _fixed_result(meta: dict) -> dict | None:
    text = _read_fixed()
    if not text:
        return None

    # The fixed text already contains the hashtags, so `full` is just the text.
    hashtags = _tag_list(text) or DEFAULT_TAGS

    title = (meta.get("title") or "").strip()[:70]
    if not title:
        title = "Kitiboo 😺"

    return {
        "title": title,
        "caption": text,
        "hashtags": hashtags,
        "full": text,
    }


def fixed_only(meta: dict) -> dict:
    """Return the fixed caption without any AI work (title left for the user)."""
    fixed = _fixed_result(meta)
    if fixed:
        fixed["title"] = ""
        return fixed
    text = _fallback([], meta)["caption"]
    return {"title": "", "caption": text, "hashtags": DEFAULT_TAGS, "full": text}


async def generate(video_path: Path, meta: dict, workdir: Path) -> dict:
    """Return {'title', 'caption', 'hashtags', 'full'} for the clip."""
    if config.USE_FIXED_CAPTION:
        fixed = _fixed_result(meta)
        if fixed:
            # Caption stays the same; only the YouTube hook title is per-video.
            frames = video.extract_frames(video_path, workdir, count=3)
            hook = await _gemini_title(frames, meta)
            if hook:
                fixed["title"] = hook
            log.info("fixed caption; youtube title = %s", fixed["title"])
            return fixed

    frames = video.extract_frames(video_path, workdir, count=3)
    raw = await _gemini(frames, meta)
    data = _parse(raw, frames, meta)

    hashtags = data["hashtags"] or DEFAULT_TAGS
    parts = [data["caption"].strip()]
    credit = _credit(meta)
    if credit:
        parts.append(credit)
    parts.append(" ".join(hashtags))
    full = "\n\n".join(p for p in parts if p)

    return {
        "title": data["title"],
        "caption": data["caption"],
        "hashtags": hashtags,
        "full": full,
    }
