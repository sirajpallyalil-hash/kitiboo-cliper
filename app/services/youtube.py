"""Upload a clip to YouTube as a Short (blocking; call via asyncio.to_thread)."""
from __future__ import annotations

import logging
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .. import config

log = logging.getLogger(__name__)

TOKEN_URI = "https://oauth2.googleapis.com/token"
CATEGORY_PETS = "15"


class YouTubeError(RuntimeError):
    pass


def _credentials() -> Credentials:
    if not (config.YOUTUBE_CLIENT_ID and config.YOUTUBE_CLIENT_SECRET and config.YOUTUBE_REFRESH_TOKEN):
        raise YouTubeError("YouTube is not configured (client id/secret/refresh token).")
    return Credentials(
        token=None,
        refresh_token=config.YOUTUBE_REFRESH_TOKEN,
        token_uri=TOKEN_URI,
        client_id=config.YOUTUBE_CLIENT_ID,
        client_secret=config.YOUTUBE_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )


def upload_short(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str] | None = None,
) -> str:
    creds = _credentials()
    service = build("youtube", "v3", credentials=creds, cache_discovery=False)

    title = (title or "Cat short")[:100]
    desc = (description or "").strip()
    if "#Shorts" not in desc:
        desc = f"{desc}\n\n#Shorts".strip()

    body = {
        "snippet": {
            "title": title,
            "description": desc[:5000],
            "tags": (tags or [])[:30],
            "categoryId": CATEGORY_PETS,
        },
        "status": {
            "privacyStatus": config.YOUTUBE_PRIVACY,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(video_path), mimetype="video/*", resumable=True)
    request = service.videos().insert(
        part="snippet,status", body=body, media_body=media
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            log.info("youtube upload %d%%", int(status.progress() * 100))

    video_id = response.get("id")
    if not video_id:
        raise YouTubeError(f"upload returned no id: {response}")
    return f"https://youtu.be/{video_id}"
