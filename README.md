# Kitiboo Cliper 🐱

Send a video link to a Telegram bot → it downloads the clip, writes a caption with AI, and posts it to:

- **Instagram** as a Reel
- **Instagram** as a Story (9:16 letterboxed, optional)
- **YouTube** as a Short

Runs on Render's free tier (no credit card), kept awake with a free uptime pinger.

---

## How it works

```
Telegram link ──► bot (Render / Docker)
                    ├─ yt-dlp downloads the clip
                    ├─ Gemini (or OCR fallback) writes title + caption + hashtags
                    ├─ serves the clip at  https://<app>.onrender.com/media/...  (public)
                    ├─ asks you: "What time should I post it?"
                    ├─ waits until that time
                    ├─ Instagram Graph API → Reel (+ Story)
                    ├─ YouTube Data API → Short
                    ├─ deletes the temp files
                    └─ replies with the post links
```

**Scheduling:** after you send a link, the bot prepares the clip and asks for a time.
Reply with `6pm`, `18:30`, `tomorrow 9am`, or `2026-12-05 21:00`. It then posts
automatically at that time and messages you the links.

Instagram's API needs a **public video URL**, which is why the service hosts each clip until it is published.

**Commands:**
- `/scheduled` – list upcoming posts
- `/cancel` – drop the clip waiting for a time
- `/clearschedule` – delete all scheduled posts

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

By default the bot uses **one fixed caption for every post** (edit `app/fixed_caption.txt`)
and generates a **different YouTube hook title for each video** with AI.

1. Get a free key: <https://aistudio.google.com/apikey>.
2. Set `GEMINI_API_KEY` — used only for the per-video title.

Without a key, the title falls back to the original clip's title.

Want fully AI-written captions too? Set `USE_FIXED_CAPTION=false`; then the AI writes the
caption, hashtags and title for each clip. Without a key it falls back to **Tesseract OCR**
on the video frames and builds a template caption.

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
    caption.py           Gemini / OCR captions + hashtags + credit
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
