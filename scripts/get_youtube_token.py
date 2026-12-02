"""One-time helper: get a YouTube refresh token for uploads.

Usage:
  1. Put YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env
     (Google Cloud -> APIs & Services -> Credentials -> OAuth client -> Desktop app)
  2. python scripts/get_youtube_token.py
  3. Copy the printed YOUTUBE_REFRESH_TOKEN into .env / Render env vars.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def main() -> None:
    load_dotenv()
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env first.")
        return

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, scopes=SCOPES)
    creds = flow.run_local_server(port=0)

    if not creds.refresh_token:
        print(
            "\nNo refresh token returned. Remove access at "
            "https://myaccount.google.com/permissions and run again."
        )
        return

    print("\nAdd this to your environment:\n")
    print(f"YOUTUBE_REFRESH_TOKEN={creds.refresh_token}\n")


if __name__ == "__main__":
    main()
