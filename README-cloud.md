# Telegram video bot on Render (isolated branch)

This branch runs a private Telegram video bot on a Render web service using Telegram webhooks. The existing clipping project's main branch stays untouched.

## Required private environment configuration
* BOT_TOKEN: Telegram bot token from BotFather. Never put this in GitHub.
* ALLOWED_USERS: numeric Telegram user ID (comma separated for multiple).
* WEBHOOK_SECRET: a random, URL-safe secret; recommended.
* YOUTUBE_API_KEY: optional official metadata access.

Render provides RENDER_EXTERNAL_URL automatically. Once BOT_TOKEN is configured and a new deployment starts, the service registers a Telegram webhook at /telegram/webhook.

## Cautions
* Free Render web services sleep when idle; cold starts may add up to a minute.
* All in-memory downloads and queue state may disappear upon restart.
* Approved video IDs are stored locally and may be lost upon restart; re-approve when prompted.
* Temporary media is deleted after delivery.
* Cloud datacenter IPs may be blocked or throttled by YouTube.
* Telegram file output is capped below 49 MB and may require CPU-intensive compression.
* Do not run the same bot with polling locally simultaneously.
* Only download content you own or have permission to download.
