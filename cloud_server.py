"""Telegram webhook entrypoint for a Render web service."""
import asyncio
import logging
import os
from aiohttp import web
from aiogram import Bot
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from bot import dp, worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("cloud_bot")

async def health(request):
    return web.json_response({"service":"telegram-video-bot","configured":bool(request.app["telegram_bot"]),"status":"ok"})

async def startup(app):
    bot = app["telegram_bot"]
    if not bot:
        log.warning("BOT_TOKEN not configured: health endpoint online, bot not active.")
        return
    url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if not url:
        url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not url.startswith("https://"):
        raise RuntimeError("A public HTTPS URL is required to register a webhook")
    secret = os.getenv("WEBHOOK_SECRET", "").strip() or None
    await bot.set_webhook(url + "/telegram/webhook", secret_token=secret, allowed_updates=dp.resolve_used_update_types())
    app["worker_tasks"] = [asyncio.create_task(worker(bot)) for _ in range(2)]
    log.info("Webhook registered, background media workers active")

async def cleanup(app):
    for task in app["worker_tasks"]:
        task.cancel()
    if app["worker_tasks"]:
        await asyncio.gather(*app["worker_tasks"], return_exceptions=True)
    bot = app["telegram_bot"]
    if bot:
        await bot.session.close()

def build_app():
    app = web.Application(client_max_size=2*1024*1024)
    token = os.getenv("BOT_TOKEN", "").strip()
    bot = Bot(token) if token else None
    app["telegram_bot"] = bot
    app["worker_tasks"] = []
    app.router.add_get("/health", health)
    if bot:
        secret = os.getenv("WEBHOOK_SECRET", "").strip() or None
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path="/telegram/webhook")
        setup_application(app, dp, bot=bot)
    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    return app

if __name__ == "__main__":
    web.run_app(build_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
