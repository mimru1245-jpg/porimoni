import asyncio
import json
import logging
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from dotenv import load_dotenv
from pymongo import AsyncMongoClient

load_dotenv()

TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Dhaka"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "telegram_video_bot")

DEFAULT_FREE_CREDITS = int(os.getenv("DAILY_FREE_CREDITS", "1"))
DEFAULT_DELETE_MINUTES = int(os.getenv("AUTO_DELETE_MINUTES", "20"))

mongo_client = AsyncMongoClient(MONGO_URI)
mongo_db = mongo_client[MONGO_DB_NAME]

users_col = mongo_db["users"]
videos_col = mongo_db["videos"]
tasks_col = mongo_db["tasks"]
sent_videos_col = mongo_db["sent_videos"]
settings_col = mongo_db["settings"]
logs_col = mongo_db["activity_logs"]


# ==========================================
# SETTINGS & ACTIVITY LOGGING (MONGODB)
# ==========================================

async def get_bot_settings() -> dict:
    """Fetches dynamic settings from MongoDB 'settings' collection."""
    doc = await settings_col.find_one({"_id": "bot_config"})
    if not doc:
        doc = {
            "_id": "bot_config",
            "daily_free_credits": DEFAULT_FREE_CREDITS,
            "auto_delete_minutes": DEFAULT_DELETE_MINUTES,
            "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }
        await settings_col.insert_one(doc)
    return {
        "daily_free_credits": int(doc.get("daily_free_credits", DEFAULT_FREE_CREDITS)),
        "auto_delete_minutes": int(doc.get("auto_delete_minutes", DEFAULT_DELETE_MINUTES)),
    }


async def log_user_action(
    user_id: int,
    action: str,
    details: str = "",
    chat_type: str = "private",
    username: str = "",
    full_name: str = "",
):
    """Records user actions in MongoDB for the standalone Flask Admin Panel."""
    try:
        await logs_col.insert_one({
            "user_id": user_id,
            "username": username,
            "full_name": full_name,
            "chat_type": chat_type,
            "action": action,
            "details": details,
            "created_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "ts": int(datetime.now(TZ).timestamp()),
        })
    except Exception as e:
        logging.warning(f"Failed to write activity log: {e}")


# ==========================================
# DB INDEXES & OPTIONAL JSON SEEDER
# ==========================================

async def init_db():
    # Drop legacy unique index 'id_1' if present from an earlier schema
    try:
        await users_col.drop_index("id_1")
        logging.info("Dropped legacy 'id_1' index from users collection.")
    except Exception:
        pass

    await users_col.create_index(
        "user_id",
        unique=True,
        partialFilterExpression={"user_id": {"$type": "number"}},
    )
    await sent_videos_col.create_index("delete_after_ts")
    await logs_col.create_index([("ts", -1)])

    await get_bot_settings()

    if await videos_col.count_documents({}) == 0:
        v_path = os.path.join(BASE_DIR, "video.json")
        if os.path.exists(v_path):
            with open(v_path, "r", encoding="utf-8") as f:
                raw_videos = json.load(f)
            if raw_videos:
                cleaned = []
                for item in raw_videos:
                    doc = dict(item)
                    doc.pop("_id", None)
                    cleaned.append(doc)
                await videos_col.insert_many(cleaned)
                logging.info(f"Seeded {len(cleaned)} videos from video.json into MongoDB.")

    if await tasks_col.count_documents({}) == 0:
        t_path = os.path.join(BASE_DIR, "task.json")
        if os.path.exists(t_path):
            with open(t_path, "r", encoding="utf-8") as f:
                raw_tasks = json.load(f)
            if raw_tasks:
                cleaned = []
                for item in raw_tasks:
                    doc = dict(item)
                    doc.pop("_id", None)
                    cleaned.append(doc)
                await tasks_col.insert_many(cleaned)
                logging.info(f"Seeded {len(cleaned)} tasks from task.json into MongoDB.")


# ==========================================
# KEYBOARDS & TIME HELPERS
# ==========================================

def _today_str() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🎬 Get Video")]],
        resize_keyboard=True,
        persistent=True,
    )


def build_tasks_inline_keyboard(pending_tasks: list[dict]) -> InlineKeyboardMarkup:
    buttons = []
    for task in pending_tasks:
        icon = "👥" if task.get("type") == "group" else "📢"
        title = task.get("title", "Join now")
        bonus = int(task.get("bonus_videos", 1))
        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {title} (+{bonus} Video{'s' if bonus > 1 else ''})",
                url=task["url"],
            )
        ])
    buttons.append([
        InlineKeyboardButton(text="✅ Verify & Claim Bonus", callback_data="verify_tasks")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def time_until_midnight_str() -> str:
    now = datetime.now(TZ)
    next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    remaining = next_midnight - now
    hours, remainder = divmod(int(remaining.total_seconds()), 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes}m"


# ==========================================
# USER REGISTRATION & 12:00 AM DAILY RESET
# ==========================================

async def get_or_register_user(user_id: int, username: str | None = None, full_name: str = "") -> tuple[dict, bool]:
    today = _today_str()
    cfg = await get_bot_settings()
    free_credits = cfg["daily_free_credits"]

    existing = await users_col.find_one({"$or": [{"user_id": user_id}, {"id": user_id}]})

    if not existing:
        new_doc = {
            "id": user_id,
            "user_id": user_id,
            "username": username or "",
            "full_name": full_name,
            "credits": free_credits,
            "last_reset_date": today,
            "watched_videos": [],
            "completed_tasks": [],
            "joined_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }
        await users_col.update_one(
            {"user_id": user_id},
            {"$setOnInsert": new_doc},
            upsert=True,
        )
        created = await users_col.find_one({"user_id": user_id}) or new_doc
        return created, True

    updates = {
        "id": user_id,
        "user_id": user_id,
        "username": username or "",
        "full_name": full_name,
    }
    if existing.get("last_reset_date") != today:
        updates["last_reset_date"] = today
        updates["completed_tasks"] = []
        if existing.get("credits", 0) < free_credits:
            updates["credits"] = free_credits

    await users_col.update_one({"_id": existing["_id"]}, {"$set": updates})
    existing.update(updates)
    return existing, False


async def get_user(user_id: int) -> dict | None:
    user = await users_col.find_one({"user_id": user_id})
    if not user:
        return None

    today = _today_str()
    cfg = await get_bot_settings()
    free_credits = cfg["daily_free_credits"]

    if user.get("last_reset_date") != today:
        updates = {
            "last_reset_date": today,
            "completed_tasks": [],
        }
        if user.get("credits", 0) < free_credits:
            updates["credits"] = free_credits
        await users_col.update_one({"user_id": user_id}, {"$set": updates})
        user.update(updates)

    return user


async def reset_all_users_daily() -> int:
    today = _today_str()
    cfg = await get_bot_settings()
    free_credits = cfg["daily_free_credits"]

    res1 = await users_col.update_many(
        {"last_reset_date": {"$ne": today}, "credits": {"$lt": free_credits}},
        {"$set": {"last_reset_date": today, "credits": free_credits, "completed_tasks": []}},
    )
    res2 = await users_col.update_many(
        {"last_reset_date": {"$ne": today}},
        {"$set": {"last_reset_date": today, "completed_tasks": []}},
    )
    return res1.modified_count + res2.modified_count


async def midnight_reset_loop():
    while True:
        try:
            now = datetime.now(TZ)
            next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=1, microsecond=0)
            sleep_seconds = (next_midnight - now).total_seconds()
            logging.info(f"Next 12:00 AM MongoDB credit & task reset in {int(sleep_seconds)}s.")
            await asyncio.sleep(sleep_seconds)

            count = await reset_all_users_daily()
            logging.info(f"12:00 AM Reset complete: reset credits & tasks for {count} user(s).")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logging.error(f"Error in midnight_reset_loop: {e}")
            await asyncio.sleep(60)


# ==========================================
# VIDEO & TASK LOGIC (MONGODB)
# ==========================================

def get_video_unique_key(video: dict) -> str:
    if video.get("_id"):
        return str(video["_id"])
    if video.get("id") is not None:
        return f"id_{video['id']}"
    return f"{video['channel_id']}_{video['message_id']}"


def get_task_unique_key(task: dict) -> str:
    if task.get("_id"):
        return str(task["_id"])
    return str(task.get("chat_id"))


async def get_next_unwatched_video(user_id: int) -> dict | None:
    user = await get_user(user_id)
    if not user:
        return None

    watched = set(user.get("watched_videos", []))
    cursor = videos_col.find({}).sort("_id", 1)
    async for video in cursor:
        if get_video_unique_key(video) not in watched:
            return video
    return None


async def cache_video_file_id(video: dict, file_id: str, media_type: str):
    if video.get("_id"):
        await videos_col.update_one(
            {"_id": video["_id"]},
            {"$set": {"file_id": file_id, "media_type": media_type}},
        )


async def mark_video_sent(user_id: int, video: dict):
    v_key = get_video_unique_key(video)
    await users_col.update_one(
        {"user_id": user_id},
        {
            "$addToSet": {"watched_videos": v_key},
            "$inc": {"credits": -1},
        },
    )
    await users_col.update_one(
        {"user_id": user_id, "credits": {"$lt": 0}},
        {"$set": {"credits": 0}},
    )


async def log_sent_video_for_deletion(
    chat_id: int,
    sent_message_id: int,
    user_id: int,
    video: dict,
    ephemeral_message_id: int | None = None,
):
    cfg = await get_bot_settings()
    delete_minutes = cfg["auto_delete_minutes"]

    now = datetime.now(TZ)
    delete_time = now + timedelta(minutes=delete_minutes)

    await sent_videos_col.insert_one({
        "chat_id": chat_id,
        "message_id": sent_message_id,
        "ephemeral_message_id": ephemeral_message_id,
        "user_id": user_id,
        "video_key": get_video_unique_key(video),
        "sent_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "delete_after_ts": int(delete_time.timestamp()),
    })


async def get_active_tasks() -> list[dict]:
    cursor = tasks_col.find({"enabled": {"$in": [1, "1", True]}}).sort("order", 1)
    return await cursor.to_list(length=None)

async def get_pending_tasks_for_user(user_id: int) -> list[dict]:
    user = await get_user(user_id)
    completed = set(user.get("completed_tasks", [])) if user else set()
    active_tasks = await get_active_tasks()
    return [t for t in active_tasks if get_task_unique_key(t) not in completed]


async def claim_task_bonus(user_id: int, task: dict) -> int:
    t_key = get_task_unique_key(task)
    bonus = int(task.get("bonus_videos", 1))

    result = await users_col.update_one(
        {"user_id": user_id, "completed_tasks": {"$ne": t_key}},
        {
            "$push": {"completed_tasks": t_key},
            "$inc": {"credits": bonus},
        },
    )
    return bonus if result.modified_count > 0 else 0


# ==========================================
# CRON VIDEO DELETION LOGIC (MONGODB)
# ==========================================

async def run_cron_delete_expired_videos(bot: Bot) -> dict:
    now_ts = int(datetime.now(TZ).timestamp())
    expired_cursor = sent_videos_col.find({"delete_after_ts": {"$lte": now_ts}})
    expired_items = await expired_cursor.to_list(length=None)

    deleted_count = 0
    removed_stale_count = 0
    deleted_ids = []

    for item in expired_items:
        eph_id = item.get("ephemeral_message_id")
        try:
            if eph_id:
                await bot.delete_ephemeral_message(
                    chat_id=item["chat_id"],
                    receiver_user_id=item["user_id"],
                    ephemeral_message_id=eph_id,
                )
            else:
                await bot.delete_message(
                    chat_id=item["chat_id"],
                    message_id=item["message_id"],
                )
            deleted_count += 1
        except Exception as e:
            logging.warning(
                f"Cron delete skipped/already gone for chat={item['chat_id']} msg={item['message_id']} eph={eph_id}: {e}"
            )
            removed_stale_count += 1

        deleted_ids.append(item["_id"])

    if deleted_ids:
        await sent_videos_col.delete_many({"_id": {"$in": deleted_ids}})

    remaining = await sent_videos_col.count_documents({})
    return {
        "status": "ok",
        "deleted_from_chat_and_db": deleted_count,
        "removed_stale_from_db": removed_stale_count,
        "remaining_in_db": remaining,
        "checked_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
    }


# ==========================================
# PRIVATE CHAT BOT FLOW HANDLERS
# ==========================================

async def send_video_to_user(bot: Bot, chat_id: int, user_id: int) -> bool:
    user_data = await get_user(user_id)
    if not user_data:
        return False

    cfg = await get_bot_settings()
    delete_mins = cfg["auto_delete_minutes"]

    if user_data.get("credits", 0) <= 0:
        await log_user_action(
            user_id, "no_credits", "Tried to get video with 0 credits", "private",
            user_data.get("username", ""), user_data.get("full_name", "")
        )
        pending = await get_pending_tasks_for_user(user_id)
        wait_time = time_until_midnight_str()
        if pending:
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    "⚠️ <b>You have 0 video credits left!</b>\n\n"
                    f"🕛 Free credit & tasks reset automatically at <b>12:00 AM</b> (in <b>{wait_time}</b>).\n"
                    "Or complete the tasks below to earn bonus videos right now:"
                ),
                parse_mode="HTML",
                reply_markup=build_tasks_inline_keyboard(pending),
            )
        else:
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    "⚠️ <b>You have 0 video credits left!</b>\n\n"
                    f"🕛 Your free daily video & tasks reset automatically at <b>12:00 AM</b> (in <b>{wait_time}</b>)."
                ),
                parse_mode="HTML",
                reply_markup=main_reply_keyboard(),
            )
        return False

    video = await get_next_unwatched_video(user_id)
    if not video:
        await log_user_action(
            user_id, "library_finished", "Watched all available videos", "private",
            user_data.get("username", ""), user_data.get("full_name", "")
        )
        await bot.send_message(
            chat_id=chat_id,
            text="🎉 You have already watched all available videos in our library!",
            reply_markup=main_reply_keyboard(),
        )
        return False

    try:
        sent_msg = await bot.copy_message(
            chat_id=chat_id,
            from_chat_id=video["channel_id"],
            message_id=video["message_id"],
            caption=(
                "🔒 <i>Protected Video (Forwarding & Saving Disabled)</i>\n"
                f"⏳ <i>This video will be automatically deleted in {delete_mins} minutes.</i>"
            ),
            parse_mode="HTML",
            protect_content=True,
        )

        await mark_video_sent(user_id, video)
        await log_sent_video_for_deletion(chat_id, sent_msg.message_id, user_id, video)
        await log_user_action(
            user_id,
            "watch_video",
            f"Received video msg_id={video['message_id']} (deletes in {delete_mins}m)",
            "private",
            user_data.get("username", ""),
            user_data.get("full_name", ""),
        )
        return True

    except Exception as e:
        logging.error(f"Failed to send video {video} to {user_id}: {e}")
        await bot.send_message(
            chat_id=chat_id,
            text="❌ Failed to fetch video from the channel. Ensure the bot is an admin in the source channel.",
        )
        return False


async def process_start_command(message: Message, bot: Bot):
    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name

    user_data, is_new = await get_or_register_user(user_id, username, full_name)
    cfg = await get_bot_settings()
    daily_free = cfg["daily_free_credits"]

    if is_new:
        await log_user_action(user_id, "register", f"New user joined (+{daily_free} free credits)", "private", username, full_name)
        await message.answer(
            f"👋 Welcome, <b>{full_name}</b>!\n"
            f"You have been registered and unlocked <b>{daily_free} Free Video(s)</b>. Sending now...",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        await send_video_to_user(bot, message.chat.id, user_id)
    else:
        await log_user_action(user_id, "start", "Opened bot (/start)", "private", username, full_name)
        credits = user_data.get("credits", 0)
        await message.answer(
            f"👋 Welcome back, <b>{full_name}</b>!\n"
            f"🎟 Available Credits: <b>{credits}</b>\n"
            f"🕛 <i>{daily_free} free video(s) & tasks reset every day at 12:00 AM.</i>\n\n"
            "Tap <b>🎬 Get Video</b> below to watch.",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )


async def process_get_video_button(message: Message, bot: Bot):
    user_id = message.from_user.id
    await get_or_register_user(user_id, message.from_user.username, message.from_user.full_name)
    await send_video_to_user(bot, message.chat.id, user_id)


async def process_verify_tasks_callback(callback: CallbackQuery, bot: Bot):
    user_id = callback.from_user.id
    username = callback.from_user.username or ""
    full_name = callback.from_user.full_name
    pending_tasks = await get_pending_tasks_for_user(user_id)

    if not pending_tasks:
        await callback.answer("All active tasks are already completed for today!", show_alert=True)
        return

    newly_completed = 0
    total_bonus = 0
    still_pending = []

    for task in pending_tasks:
        try:
            member = await bot.get_chat_member(
                chat_id=task["chat_id"], user_id=user_id
            )
            if member.status in (
                ChatMemberStatus.MEMBER,
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.CREATOR,
            ):
                awarded = await claim_task_bonus(user_id, task)
                if awarded > 0:
                    newly_completed += 1
                    total_bonus += awarded
            else:
                still_pending.append(task)
        except Exception as e:
            logging.warning(f"Membership check failed for chat {task.get('chat_id')}: {e}")
            still_pending.append(task)

    if newly_completed > 0:
        await log_user_action(
            user_id,
            "complete_task",
            f"Verified {newly_completed} task(s), earned +{total_bonus} credits",
            "private",
            username,
            full_name,
        )
        await callback.message.edit_text(
            f"🎉 <b>Verified!</b> You completed {newly_completed} task(s) and earned <b>+{total_bonus} bonus video(s)</b>.\n\n"
            "Tap <b>🎬 Get Video</b> below to claim your video!",
            parse_mode="HTML",
        )
        await callback.answer(f"+{total_bonus} bonus videos added!", show_alert=False)
    else:
        await callback.answer(
            "❌ You haven't joined the required channel/group yet. Join first, then tap Verify!",
            show_alert=True,
        )
        if still_pending:
            await callback.message.edit_reply_markup(
                reply_markup=build_tasks_inline_keyboard(still_pending)
            )
