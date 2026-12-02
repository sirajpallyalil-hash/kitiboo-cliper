"""Helper: turn a short-lived Meta token into a long-lived Page token,
find the Instagram business account id, and print the values you need.

Usage:
  python scripts/refresh_meta_token.py <SHORT_LIVED_USER_TOKEN>

Requires META_APP_ID and META_APP_SECRET in .env
(Graph API Explorer gives you a short-lived user token.)
"""
from __future__ import annotations

import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()
VERSION = os.getenv("GRAPH_VERSION", "v21.0")
BASE = f"https://graph.facebook.com/{VERSION}"


def main() -> None:
    short = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SHORT_TOKEN", "")
    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    if not short or not app_id or not app_secret:
        print(
            "Usage: python scripts/refresh_meta_token.py <SHORT_LIVED_USER_TOKEN>\n"
            "and set META_APP_ID / META_APP_SECRET in .env"
        )
        return

    # 1) short-lived user token -> long-lived user token
    r = httpx.get(
        f"{BASE}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short,
        },
        timeout=30,
    )
    payload = r.json()
    if "access_token" not in payload:
        print("Token exchange failed:", payload)
        return
    user_token = payload["access_token"]
    print(f"Long-lived user token valid for ~{payload.get('expires_in', 0) // 86400} days")

    # 2) list Pages (the Page token here is long-lived) + linked IG account
    r = httpx.get(
        f"{BASE}/me/accounts",
        params={
            "access_token": user_token,
            "fields": "name,id,access_token,instagram_business_account{id,username}",
        },
        timeout=30,
    )
    accounts = r.json()
    if "data" not in accounts:
        print("Could not read pages:", accounts)
        return

    for page in accounts["data"]:
        ig = page.get("instagram_business_account") or {}
        print("\n--- Page:", page.get("name"), "---")
        print("Page id:", page.get("id"))
        print("Instagram user id:", ig.get("id"))
        print("Instagram username:", ig.get("username"))
        print("META_ACCESS_TOKEN=" + (page.get("access_token") or ""))
        print("IG_USER_ID=" + (ig.get("id") or ""))

    print(
        "\nCopy META_ACCESS_TOKEN and IG_USER_ID above into .env / Render. "
        "The Page token is long-lived; refresh it before it expires."
    )


if __name__ == "__main__":
    main()
