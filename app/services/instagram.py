"""Instagram Graph API publishing (Reels + Stories)."""
from __future__ import annotations

import asyncio
import logging

import httpx

from .. import config

log = logging.getLogger(__name__)

BASE = f"https://graph.facebook.com/{config.GRAPH_VERSION}"


class InstagramError(RuntimeError):
    pass


def _check(payload: dict) -> dict:
    if isinstance(payload, dict) and "error" in payload:
        err = payload["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise InstagramError(msg or "unknown Instagram API error")
    return payload


async def _create_container(client: httpx.AsyncClient, payload: dict) -> str:
    data = {**payload, "access_token": config.META_ACCESS_TOKEN}
    resp = await client.post(f"{BASE}/{config.IG_USER_ID}/media", data=data)
    body = _check(resp.json())
    creation_id = body.get("id")
    if not creation_id:
        raise InstagramError(f"no creation id returned: {body}")
    return creation_id


async def _wait_ready(client: httpx.AsyncClient, creation_id: str, timeout_s: int = 240) -> None:
    waited = 0
    while waited < timeout_s:
        resp = await client.get(
            f"{BASE}/{creation_id}",
            params={
                "fields": "status_code,status",
                "access_token": config.META_ACCESS_TOKEN,
            },
        )
        body = _check(resp.json())
        status = body.get("status_code") or body.get("status")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise InstagramError("Instagram could not process the video (ERROR).")
        await asyncio.sleep(5)
        waited += 5
    raise InstagramError("Instagram processing timed out.")


async def _publish(client: httpx.AsyncClient, creation_id: str) -> str:
    resp = await client.post(
        f"{BASE}/{config.IG_USER_ID}/media_publish",
        data={"creation_id": creation_id, "access_token": config.META_ACCESS_TOKEN},
    )
    body = _check(resp.json())
    media_id = body.get("id")
    if not media_id:
        raise InstagramError(f"publish returned no id: {body}")
    return media_id


async def publish_reel(video_url: str, caption: str) -> str:
    if not config.IG_USER_ID or not config.META_ACCESS_TOKEN:
        raise InstagramError("Instagram is not configured (IG_USER_ID / META_ACCESS_TOKEN).")
    if not config.PUBLIC_BASE_URL:
        raise InstagramError("PUBLIC_BASE_URL is not set, so Instagram cannot fetch the video.")

    async with httpx.AsyncClient(timeout=120) as client:
        creation_id = await _create_container(
            client,
            {
                "media_type": "REELS",
                "video_url": video_url,
                "caption": caption,
                "share_to_feed": "true",
            },
        )
        await _wait_ready(client, creation_id)
        return await _publish(client, creation_id)


async def publish_story(video_url: str) -> str:
    if not config.IG_USER_ID or not config.META_ACCESS_TOKEN:
        raise InstagramError("Instagram is not configured (IG_USER_ID / META_ACCESS_TOKEN).")
    async with httpx.AsyncClient(timeout=120) as client:
        creation_id = await _create_container(
            client, {"media_type": "STORIES", "video_url": video_url}
        )
        await _wait_ready(client, creation_id)
        return await _publish(client, creation_id)


async def get_permalink(media_id: str) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{BASE}/{media_id}",
                params={
                    "fields": "permalink",
                    "access_token": config.META_ACCESS_TOKEN,
                },
            )
            return _check(resp.json()).get("permalink")
    except Exception as exc:  # noqa: BLE001
        log.warning("could not fetch permalink: %s", exc)
        return None
