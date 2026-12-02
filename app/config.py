"""Configuration loaded from environment variables."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# --- paths ---------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", "./data")).resolve()
MEDIA_DIR = DATA_DIR / "media"
WORK_DIR = DATA_DIR / "work"

# --- telegram ------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_ALLOWED_USER_ID = _int("TELEGRAM_ALLOWED_USER_ID", 0)
# e.g. TELEGRAM_ALLOWED_USERNAME=sirajyousaf (without the @)
TELEGRAM_ALLOWED_USERNAME = os.getenv("TELEGRAM_ALLOWED_USERNAME", "").lstrip("@").strip()

# --- scheduling ----------------------------------------------------------
# Any IANA timezone, e.g. Asia/Kolkata, Asia/Karachi, Europe/London.
TIMEZONE = os.getenv("TIMEZONE", "Asia/Kolkata").strip()

# --- ai ------------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

# true = same caption for every post (edit app/fixed_caption.txt).
# A per-video AI title is still generated for YouTube when GEMINI_API_KEY is set.
USE_FIXED_CAPTION = _bool("USE_FIXED_CAPTION", True)
FIXED_CAPTION_FILE = Path(
    os.getenv("FIXED_CAPTION_FILE", str(BASE_DIR / "app" / "fixed_caption.txt"))
)

# --- instagram -----------------------------------------------------------
IG_USER_ID = os.getenv("IG_USER_ID", "").strip()
META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN", "").strip()
GRAPH_VERSION = os.getenv("GRAPH_VERSION", "v21.0").strip()
POST_STORY = _bool("POST_STORY", True)

# --- youtube -------------------------------------------------------------
YOUTUBE_CLIENT_ID = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
YOUTUBE_CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
YOUTUBE_REFRESH_TOKEN = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip()
YOUTUBE_PRIVACY = os.getenv("YOUTUBE_PRIVACY", "public").strip()

# --- runtime -------------------------------------------------------------
PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
).rstrip("/")
COOKIES_B64 = os.getenv("COOKIES_B64", "").strip()
# Path to a Netscape cookies.txt (e.g. a Render secret file mounted at /etc/secrets/...).
COOKIES_FILE = os.getenv("COOKIES_FILE", "").strip()
MAX_VIDEO_MB = _int("MAX_VIDEO_MB", 100)

# Hard cap on a single download, and an internal keep-alive ping.
DOWNLOAD_TIMEOUT = _int("DOWNLOAD_TIMEOUT", 240)
SELF_PING_MINUTES = _int("SELF_PING_MINUTES", 10)

# Simulate posting (download + caption + scheduling) without touching platforms.
DRY_RUN = _bool("DRY_RUN", False)

INSTAGRAM_ENABLED = bool(IG_USER_ID and META_ACCESS_TOKEN)
YOUTUBE_ENABLED = bool(YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN)

# Hosts we are willing to download from.
ALLOWED_HOSTS = (
    "instagram.com",
    "instagr.am",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "fb.watch",
)
