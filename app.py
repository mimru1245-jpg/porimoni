import pydantic
if hasattr(pydantic, "FailFast"):
    pydantic.FailFast.__hash__ = lambda self: hash(type(self))

import asyncio
import logging
import os

from dotenv import load_dotenv
load_dotenv()

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramConflictError
from aiogram.filters import CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    CallbackQuery,
    Message,
)

import group
import user

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CRON_SECRET = os.getenv("CRON_SECRET", "mysecretcron123")
WEB_HOST = os.getenv("WEB_HOST", "0.0.0.0")
# Render injects PORT automatically; fallback to WEB_PORT or 8080
WEB_PORT = int(os.getenv("PORT", os.getenv("WEB_PORT", "8080")))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
router = Router()


# ==========================================
# PRIVATE CHAT ROUTES (user.py)
# ==========================================

@router.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
async def route_private_start(message: Message, bot: Bot):
    await user.process_start_command(message, bot)


@router.message(F.text == "🎬 Get Video", F.chat.type == ChatType.PRIVATE)
async def route_private_get_video(message: Message, bot: Bot):
    await user.process_get_video_button(message, bot)


@router.callback_query(F.data == "verify_tasks")
async def route_private_verify_tasks(callback: CallbackQuery, bot: Bot):
    await user.process_verify_tasks_callback(callback, bot)


# ==========================================
# GROUP / SUPERGROUP ROUTES (group.py)
# ==========================================

@router.message(CommandStart(), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def route_group_start(message: Message, bot: Bot):
    await group.process_group_start(message, bot)


@router.message(F.text == "🎬 Get Video", F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def route_group_get_video(message: Message, bot: Bot):
    await group.process_group_get_video_button(message, bot)


@router.callback_query(F.data == "grp_verify_tasks")
async def route_group_verify_tasks(callback: CallbackQuery, bot: Bot):
    await group.process_group_verify_tasks_callback(callback, bot)


# ==========================================
# HTTP CRON & HEALTH ROUTES (FOR RENDER)
# ==========================================

async def route_health(request: web.Request) -> web.Response:
    return web.json_response({"status": "running", "service": "telegram-video-bot"})


async def route_cron_delete_videos(request: web.Request) -> web.Response:
    key = request.query.get("key", "")
    if key != CRON_SECRET:
        return web.json_response({"status": "error", "message": "Unauthorized"}, status=401)

    bot: Bot = request.app["bot"]
    result = await user.run_cron_delete_expired_videos(bot)
    return web.json_response(result)


# ==========================================
# POLLING RUNNER WITH RENDER DEPLOY GRACE
# ==========================================

async def start_polling_with_retry(dp: Dispatcher, bot: Bot):
    """Handles brief TelegramConflictError overlaps when Render spins up a new deploy."""
    await asyncio.sleep(2)
    while True:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            await dp.start_polling(bot, handle_signals=False)
            break
        except TelegramConflictError:
            logging.warning("Another bot instance is shutting down on Render. Retrying polling in 3s...")
            await asyncio.sleep(3)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logging.error(f"Unexpected polling error: {e}. Retrying in 5s...")
            await asyncio.sleep(5)


# ==========================================
# STARTUP
# ==========================================

async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN is missing! Add it to Render Environment Variables or .env.")

    await user.init_db()
    await user.reset_all_users_daily()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    try:
        await bot.set_my_commands(
            commands=[
                BotCommand(
                    command="start",
                    description="Start & get your private daily video",
                    is_ephemeral=True,
                )
            ],
            scope=BotCommandScopeAllGroupChats(),
        )
    except TypeError:
        await bot.set_my_commands(
            commands=[
                BotCommand(
                    command="start",
                    description="Start & get your private daily video",
                )
            ],
            scope=BotCommandScopeAllGroupChats(),
        )

    # Start HTTP server immediately so Render health check passes right away
    web_app = web.Application()
    web_app["bot"] = bot
    web_app.router.add_get("/", route_health)
    web_app.router.add_get("/cron/delete-videos", route_cron_delete_videos)

    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, WEB_HOST, WEB_PORT)
    await site.start()
    logging.info(f"HTTP & Cron server bound to http://{WEB_HOST}:{WEB_PORT}/cron/delete-videos")

    reset_task = asyncio.create_task(user.midnight_reset_loop())

    try:
        await start_polling_with_retry(dp, bot)
    finally:
        reset_task.cancel()
        await runner.cleanup()
        await bot.session.close()
        await user.mongo_client.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
