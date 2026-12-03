import pydantic
if hasattr(pydantic, "FailFast"):
    pydantic.FailFast.__hash__ = lambda self: hash(type(self))

import asyncio
import logging
import os

from dotenv import load_dotenv
load_dotenv()  # Load variables from .env before importing user/group

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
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
WEB_PORT = int(os.getenv("WEB_PORT", "8080"))

logging.basicConfig(level=logging.INFO)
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
# HTTP CRON & HEALTH ROUTES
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
# STARTUP
# ==========================================

async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN is missing in .env file!")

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

    asyncio.create_task(user.midnight_reset_loop())

    web_app = web.Application()
    web_app["bot"] = bot
    web_app.router.add_get("/", route_health)
    web_app.router.add_get("/cron/delete-videos", route_cron_delete_videos)

    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, WEB_HOST, WEB_PORT)
    await site.start()
    logging.info(f"Cron server listening on http://{WEB_HOST}:{WEB_PORT}/cron/delete-videos?key={CRON_SECRET}")

    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await user.mongo_client.close()


if __name__ == "__main__":
    asyncio.run(main())