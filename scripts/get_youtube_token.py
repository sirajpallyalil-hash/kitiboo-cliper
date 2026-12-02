"""One-time helper: get a YouTube refresh token for uploads.

Usage:
  1. Put YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env
     (Google Cloud -> APIs & Services -> Credentials -> OAuth client -> Desktop app)
  2. Get the consent URL:      python scripts/get_youtube_token.py --url
     Open it in a browser, approve, then copy the full address-bar URL
     (it starts with http://localhost:8765/?code=... even if the page fails to load).
  3. Exchange it for a token:  python scripts/get_youtube_token.py --code "<that URL>"
     (you can also pass just the code value)
  4. Copy the printed YOUTUBE_REFRESH_TOKEN into .env / Render env vars.

Running it with no arguments starts the local-server flow instead, which does
everything automatically if a browser is available.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
REDIRECT_URI = "http://localhost:8765/"
PENDING = Path(__file__).resolve().parent.parent / "data" / "youtube_oauth_pending.json"


def _client_config() -> dict | None:
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env first.")
        return None
    return {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [REDIRECT_URI],
        }
    }


def _flow(client_config: dict):
    from google_auth_oauthlib.flow import InstalledAppFlow

    return InstalledAppFlow.from_client_config(client_config, scopes=SCOPES)


def make_url() -> int:
    client_config = _client_config()
    if not client_config:
        return 1
    flow = _flow(client_config)
    flow.redirect_uri = REDIRECT_URI
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(
        json.dumps(
            {
                "client_id": client_config["installed"]["client_id"],
                "client_secret": client_config["installed"]["client_secret"],
                "state": state,
                "code_verifier": flow.code_verifier,
                "redirect_uri": REDIRECT_URI,
            }
        ),
        encoding="utf-8",
    )
    print("\nOpen this URL and approve the YouTube upload permission:\n")
    print(url)
    print(
        "\nAfter approving, the browser will try to open "
        f"{REDIRECT_URI}?code=... and may show an error page.\n"
        "Copy the FULL address-bar URL and run:\n"
        '  python scripts/get_youtube_token.py --code "<paste URL here>"\n'
    )
    return 0


def serve() -> int:
    """Wait for the browser redirect on port 8765 and finish the login."""
    import http.server
    from urllib.parse import parse_qs as _parse_qs

    if not PENDING.exists():
        print("No pending login found. Run with --url first.")
        return 1

    holder: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            query = _parse_qs(urlparse(self.path).query)
            holder["code"] = (query.get("code") or [""])[0]
            holder["error"] = (query.get("error") or [""])[0]
            body = (
                b"<h2>Done - you can close this tab.</h2>"
                if holder.get("code")
                else b"<h2>Login failed. Check the terminal.</h2>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # keep the console clean
            return

    print("Waiting for the browser on http://localhost:8765/ ...")
    server = http.server.HTTPServer(("localhost", 8765), Handler)
    server.handle_request()

    if holder.get("error"):
        print(f"Google returned an error: {holder['error']}")
        return 1
    if not holder.get("code"):
        print("No code received. Run --url again and retry.")
        return 1
    return exchange(holder["code"])


def exchange(value: str) -> int:
    client_config = _client_config()
    if not client_config:
        return 1
    if not PENDING.exists():
        print("No pending login found. Run with --url first.")
        return 1
    pending = json.loads(PENDING.read_text(encoding="utf-8"))

    code = value.strip()
    if "code=" in code:
        query = parse_qs(urlparse(code).query)
        code = (query.get("code") or [""])[0]
    if not code:
        print("Couldn't find a code in that value.")
        return 1

    flow = _flow(client_config)
    flow.redirect_uri = pending["redirect_uri"]
    flow.code_verifier = pending.get("code_verifier")
    try:
        flow.fetch_token(code=code)
    except Exception as exc:  # noqa: BLE001
        print(f"Token exchange failed: {exc}")
        return 1

    creds = flow.credentials
    if not creds.refresh_token:
        print(
            "\nNo refresh token returned. Remove access at "
            "https://myaccount.google.com/permissions and run again."
        )
        return 1

    print("\nAdd this to your environment:\n")
    print(f"YOUTUBE_REFRESH_TOKEN={creds.refresh_token}\n")

    # Also save it locally so we can verify immediately.
    token_file = PENDING.parent / "youtube_refresh_token.txt"
    token_file.write_text(creds.refresh_token, encoding="utf-8")
    PENDING.unlink(missing_ok=True)
    return 0


def local_server() -> int:
    client_config = _client_config()
    if not client_config:
        return 1
    flow = _flow(client_config)
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
        authorization_prompt_message="Open this URL to authorize:\n{url}\n",
    )
    if not creds.refresh_token:
        print(
            "\nNo refresh token returned. Remove access at "
            "https://myaccount.google.com/permissions and run again."
        )
        return 1
    print("\nAdd this to your environment:\n")
    print(f"YOUTUBE_REFRESH_TOKEN={creds.refresh_token}\n")
    return 0


def main() -> int:
    load_dotenv()
    args = sys.argv[1:]
    if not args:
        return local_server()
    if args[0] == "--url":
        return make_url()
    if args[0] == "--serve":
        return serve()
    if args[0] == "--code":
        if len(args) < 2:
            print('Usage: python scripts/get_youtube_token.py --code "<redirect URL or code>"')
            return 1
        return exchange(" ".join(args[1:]))
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
