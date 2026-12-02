# Kitiboo Cliper 🐱

Send a video link to a Telegram bot → it downloads the clip, asks you for the YouTube title, and posts it to:

- **Instagram** as a Reel
- **Instagram** as a Story (9:16 letterboxed, optional)
- **YouTube** as a Short

Runs on Render's free tier (no credit card), kept awake with a free uptime pinger.

---

## How it works

```
Telegram link ──► bot (Render / Docker)
                    ├─ yt-dlp downloads the clip
                    ├─ uses your fixed caption (app/fixed_caption.txt)
                    ├─ asks you: "Send me the title for the YouTube Short"
                    ├─ serves the clip at  https://<app>.onrender.com/media/...  (public)
                    ├─ asks you: "What time should I post it?"
                    ├─ waits until that time
                    ├─ Instagram Graph API → Reel (+ Story)
                    ├─ YouTube Data API → Short
                    ├─ deletes the temp files
                    └─ replies with the post links
```

**Scheduling:** after you send a link, the bot downloads the clip, asks for the
YouTube title (send `/skip` to use the clip's own title), then asks for a time.
Reply with `6pm`, `18:30`, `tomorrow 9am`, or `2026-12-05 21:00`. It then posts
automatically at that time and messages you the links.

While downloading, the bot edits a single message live with a progress bar,
percentage, speed and remaining time, e.g. `██████░░░░ 62% · 1.4 MB/s · 12s left`.

Instagram's API needs a **public video URL**, which is why the service hosts each clip until it is published.

**Commands:**
- `/clip <link>` – find the best 1-minute moments in a long YouTube video
- `/status` – show what is connected
- `/scheduled` – list upcoming posts
- `/cancel` – drop the clip waiting for a title or time
- `/clearschedule` – delete all scheduled posts

### Clip mode (long videos)

```
/clip https://www.youtube.com/watch?v=...
```

1. The bot reads YouTube's **"most replayed" heatmap**.
2. It picks the top 5 non-overlapping ~55-second moments.
3. Only those sections are downloaded (not the whole hour).
4. Each one is sent to Telegram as a preview with its **most-replayed score**.
5. Reply with the number `1`–`5` to pick one; then send the title and time as usual.

The chosen clip is converted to **9:16 with a blurred background** (full frame kept,
nothing cropped) before it is posted.

### If YouTube says "Sign in to confirm you're not a bot"

YouTube blocks most datacenter IPs (Render, Railway, VPS). The bot first retries with
several player clients automatically; if all fail, it needs **your YouTube cookies**.
Until cookies are added, a successful fallback may only be **360p**.

**Easiest way — send the file to the bot:**

1. Install the browser extension **"Get cookies.txt LOCALLY"** (Chrome/Edge) or
   **"cookies.txt"** (Firefox).
2. Open <https://www.youtube.com> while signed in → extension → **Export** →
   save as `youtube-cookies.txt`.
3. In Telegram, send that file to the bot as a **document** (paperclip → File).
4. The bot replies "✅ Cookies saved" — resend your video link. Done.

Cookies sent this way live on the container and are lost on a redeploy; just send the
file again if YouTube starts blocking after an update.

**Alternative — Render secret file:** add `youtube-cookies.txt` under
**Environment → Secret Files** and set `COOKIES_FILE=/etc/secrets/youtube-cookies.txt`.
Or run `python scripts/make_cookies_b64.py youtube-cookies.txt` and paste the output
as `COOKIES_B64`.

Cookies are also used by `/clip`. They expire eventually (or when you log out); if the
block returns, export a fresh file. Prefer a spare Google account rather than your main one.

---

## Start now without Instagram

You do **not** need the Meta token to run everything else:

- **Dry run** — set `DRY_RUN=true`. The bot downloads, captions and schedules exactly as normal, but "posts" only to the chat, so you can test the whole flow with zero platform setup.
- **YouTube-only** — set the YouTube credentials and leave Instagram empty. Instagram is skipped automatically; add `IG_USER_ID` + `META_ACCESS_TOKEN` later and it turns on with no code changes.
- **Check readiness** anytime:

  ```bash
  python scripts/preflight.py
  ```

  It reports which tokens are present, whether ffmpeg is installed, whether Telegram/Instagram tokens actually work, and whether the timezone is valid.




---

## 1. Telegram (2 minutes)

1. In Telegram, message **@BotFather** → `/newbot` → pick a name → copy the **token**.
2. Message **@userinfobot** → copy your numeric **user id**.
3. Set `TELEGRAM_BOT_TOKEN` and either `TELEGRAM_ALLOWED_USER_ID` (numeric) or
   `TELEGRAM_ALLOWED_USERNAME=sirajyousaf`. Using the numeric id is more reliable,
   because usernames can change.

The bot will refuse anyone not matching one of those.

---

## 2. Instagram (the long part, free)

> You need @kitibooo as a **Creator** account linked to a **Facebook Page**. No App Review is needed to post to your own account while the app is in Development mode.

1. **Instagram app** → Settings → Account type → **Switch to Creator**.
2. **Facebook Page**: create one (or use an existing one) and link it to @kitibooo in **Meta Business Suite**.
3. **Create a Meta app**: <https://developers.facebook.com/apps> → *Create app* → type **Business**.
4. In the app dashboard, add the **Instagram Graph API** product.
5. Open **Graph API Explorer**: <https://developers.facebook.com/tools/explorer>
   - Select your app.
   - Add permissions: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`.
   - **Generate Access Token** and grant access to your Page.
6. Copy the token, then run the helper locally:

   ```bash
   pip install -r requirements.txt
   # put META_APP_ID and META_APP_SECRET in .env first
   python scripts/refresh_meta_token.py "<SHORT_LIVED_TOKEN>"
   ```

   It prints `META_ACCESS_TOKEN` (long-lived Page token) and `IG_USER_ID`.

7. Put both into `.env` / Render env vars.

**Expiry:** the Page token lasts ~60 days. Re-run the helper with a fresh Explorer token before it expires.

**Facebook crosspost:** in the Instagram app, enable *Share your reels to Facebook* once (Settings → Sharing to other apps). After that, Reels posted by the API mirror to the linked Page if your account is eligible.

---

## 3. YouTube (30–60 minutes, free)

1. <https://console.cloud.google.com> → create a project.
2. **APIs & Services → Library** → enable **YouTube Data API v3**.
3. **OAuth consent screen**:
   - User type: **External**.
   - Add your Google account as a **test user**.
   - When ready, **Publish app** (unverified is fine) so the refresh token does **not** expire every 7 days.
4. **Credentials → Create credentials → OAuth client ID → Desktop app**.
5. Put the client id/secret in `.env`, then:

   ```bash
   python scripts/get_youtube_token.py
   ```

   A browser opens; approve. It prints `YOUTUBE_REFRESH_TOKEN`.

**Quota:** each upload costs ~1600 units of the 10,000/day default. 5 Shorts/day ≈ 8,000 units — fits, but leaves little headroom. You can request a free quota increase in Google Cloud if needed.

---

## 4. Captions and YouTube titles

- The **caption** is one fixed text for every post: edit `app/fixed_caption.txt`.
- The **YouTube title** is typed by you each time: after a link is downloaded the bot
  asks for it. Send `/skip` to use the clip's original title instead.
- No AI key is required for this flow.

`GEMINI_API_KEY` / `USE_FIXED_CAPTION` remain available for optional AI captions, but the
normal bot flow does not use them.

---

## 5. Deploy to Render (free, no card)

1. Push this repo to GitHub.
2. <https://render.com> → **New → Web Service** → connect the repo.
   - Render detects the `Dockerfile` (or the `render.yaml` blueprint).
   - Plan: **Free**.
3. Add every env var from `.env.example` (mark them secret).
4. Deploy. Note your URL, e.g. `https://kitiboo-cliper.onrender.com`.
5. Set `PUBLIC_BASE_URL` to that URL and redeploy (or it will use Render's `RENDER_EXTERNAL_URL` automatically).

### Keep it awake (free)

Render sleeps a free service after 15 minutes without traffic. Create a free monitor at <https://uptimerobot.com> (or cron-job.org):

- Type: **HTTP(s)**
- URL: `https://<your-app>.onrender.com/health`
- Interval: **every 10 minutes**

---

## 6. Test locally (optional)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# ffmpeg and tesseract must be installed and on PATH
copy .env.example .env   # then fill it in
uvicorn app.main:app --reload --port 8000
```

Health check: <http://localhost:8000/health>

For Instagram locally you also need a public URL (`PUBLIC_BASE_URL`) — use a tunnel such as `cloudflared` or `ngrok` if testing Instagram from your machine.

---

## Environment variables

| Variable | Required | Notes |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | yes | from @BotFather |
| `TELEGRAM_ALLOWED_USER_ID` | one of these | your numeric id |
| `TELEGRAM_ALLOWED_USERNAME` | one of these | e.g. `sirajyousaf` (no @) |
| `TIMEZONE` | no | IANA name, default `Asia/Kolkata` |
| `USE_FIXED_CAPTION` | no | `true` = same caption for every post |
| `FIXED_CAPTION_FILE` | no | path to the caption text (default `app/fixed_caption.txt`) |
| `GEMINI_API_KEY` | no | AI captions only when `USE_FIXED_CAPTION=false` |
| `IG_USER_ID` | yes | from `refresh_meta_token.py` |
| `META_ACCESS_TOKEN` | yes | long-lived Page token |
| `META_APP_ID` / `META_APP_SECRET` | helper only | token script |
| `YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET` / `YOUTUBE_REFRESH_TOKEN` | yes | from `get_youtube_token.py` |
| `YOUTUBE_PRIVACY` | no | `public` (default), `unlisted`, `private` |
| `PUBLIC_BASE_URL` | yes* | Render sets `RENDER_EXTERNAL_URL` automatically |
| `POST_STORY` | no | `true` to also post a Story |
| `COOKIES_B64` | no | base64 of `cookies.txt` for login-locked downloads |
| `MAX_VIDEO_MB` | no | default 100 |
| `DRY_RUN` | no | `true` = test without posting |

---

## Notes & limits

- **Scheduling persistence:** scheduled jobs are saved to `data/jobs.json` and restored on restart. Render's free disk is wiped on **redeploy**, so a deploy cancels pending posts. Avoid redeploying while posts are queued.
- **Login-locked links:** some Instagram/YouTube videos need cookies. Export a Netscape `cookies.txt`, base64 it, and set `COOKIES_B64`.
- **Copyright:** you're reposting others' content. Keep the auto-credit line, and expect YouTube's reused-content policy to be strict. Mix in original/licensed clips to protect the account.
- **Render free tier:** 512 MB RAM, ephemeral disk, sleeps without traffic. The uptime pinger fixes sleep.
- **Instagram Stories** are letterboxed to 1080×1920 (content is not cropped).
- **No database:** each request is processed immediately; a restart loses nothing important.

---

## Project layout

```
app/
  main.py                FastAPI: /health, /media, starts bot + scheduler
  bot.py                 Telegram link → prepare → ask time → schedule
  scheduler.py           timed publishing (persisted to data/jobs.json)
  timeparse.py           "6pm", "tomorrow 9am", "in 2 hours" → datetime
  config.py              environment config
  services/
    downloader.py        yt-dlp download
    video.py             ffmpeg frame extraction + H.264 transcode + 9:16 padding
    caption.py           fixed caption + optional AI captions
  clipper.py           heatmap-based 1-min clip finder
    instagram.py         Graph API Reels + Stories
    youtube.py           Shorts upload
scripts/
  get_youtube_token.py   one-time YouTube OAuth
  refresh_meta_token.py  short -> long-lived Page token + IG id
tests/
  test_timeparse.py      dependency-free time parser tests
Dockerfile
render.yaml
```
