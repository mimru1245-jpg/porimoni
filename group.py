import logging
from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import (
    CallbackQuery,
    EphemeralMessageParameters,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyParameters,
)

import user as db


def group_native_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🎬 Get Video")]],
        resize_keyboard=True,
        selective=True,
    )


def group_tasks_inline_keyboard(pending_tasks: list[dict]) -> InlineKeyboardMarkup:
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
        InlineKeyboardButton(text="✅ Verify & Claim Bonus", callback_data="grp_verify_tasks")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _build_reply_params(incoming: Message | None) -> ReplyParameters | None:
    if not incoming:
        return None
    if getattr(incoming, "ephemeral_message_id", None):
        return ReplyParameters(ephemeral_message_id=incoming.ephemeral_message_id)
    return ReplyParameters(message_id=incoming.message_id)


async def send_ephemeral_text(
    bot: Bot,
    chat_id: int,
    user_id: int,
    text: str,
    incoming: Message | None = None,
    reply_markup=None,
):
    return await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        protect_content=True,
        reply_parameters=_build_reply_params(incoming),
        reply_markup=reply_markup,
        ephemeral_message_parameters=EphemeralMessageParameters(
            receiver_user_id=user_id
        ),
    )


async def _resolve_video_file_id(bot: Bot, video: dict) -> tuple[str | None, str]:
    if video.get("file_id"):
        return video["file_id"], video.get("media_type", "video")

    probe_chat = video["channel_id"]
    temp_msg = await bot.forward_message(
        chat_id=probe_chat,
        from_chat_id=video["channel_id"],
        message_id=video["message_id"],
        disable_notification=True,
    )

    file_id = None
    media_type = "video"
    if temp_msg.video:
        file_id = temp_msg.video.file_id
        media_type = "video"
    elif temp_msg.document:
        file_id = temp_msg.document.file_id
        media_type = "document"
    elif temp_msg.animation:
        file_id = temp_msg.animation.file_id
        media_type = "animation"

    try:
        await bot.delete_message(chat_id=probe_chat, message_id=temp_msg.message_id)
    except Exception:
        pass

    if file_id:
        await db.cache_video_file_id(video, file_id, media_type)

    return file_id, media_type


async def send_protected_ephemeral_video(
    bot: Bot,
    chat_id: int,
    user_id: int,
    mention_html: str,
    incoming: Message | None = None,
) -> bool:
    user_data = await db.get_user(user_id)
    if not user_data:
        return False

    cfg = await db.get_bot_settings()
    delete_mins = cfg["auto_delete_minutes"]

    if user_data.get("credits", 0) <= 0:
        await db.log_user_action(
            user_id, "no_credits", "Tried to get group video with 0 credits", "group",
            user_data.get("username", ""), user_data.get("full_name", "")
        )
        pending = await db.get_pending_tasks_for_user(user_id)
        wait_time = db.time_until_midnight_str()

        if pending:
            await send_ephemeral_text(
                bot=bot,
                chat_id=chat_id,
                user_id=user_id,
                incoming=incoming,
                text=(
                    f"⚠️ {mention_html}, <b>you have 0 video credits left!</b>\n\n"
                    f"🕛 Free credit & tasks reset automatically at <b>12:00 AM</b> (in <b>{wait_time}</b>).\n"
                    "Join the channel/group below to earn bonus videos right now:"
                ),
                reply_markup=group_tasks_inline_keyboard(pending),
            )
        else:
            await send_ephemeral_text(
                bot=bot,
                chat_id=chat_id,
                user_id=user_id,
                incoming=incoming,
                text=(
                    f"⚠️ {mention_html}, <b>you have 0 video credits left!</b>\n\n"
                    f"🕛 Your next free daily video & tasks reset at <b>12:00 AM</b> (in <b>{wait_time}</b>)."
                ),
                reply_markup=group_native_keyboard(),
            )
        return False

    video = await db.get_next_unwatched_video(user_id)
    if not video:
        await db.log_user_action(
            user_id, "library_finished", "Watched all available videos", "group",
            user_data.get("username", ""), user_data.get("full_name", "")
        )
        await send_ephemeral_text(
            bot=bot,
            chat_id=chat_id,
            user_id=user_id,
            incoming=incoming,
            text=f"🎉 {mention_html}, you have already watched all available videos in our library!",
            reply_markup=group_native_keyboard(),
        )
        return False

    try:
        file_id, media_type = await _resolve_video_file_id(bot, video)
        if not file_id:
            raise ValueError(f"Message {video['message_id']} in {video['channel_id']} has no video/document.")

        caption = (
            f"🎬 Only for {mention_html}\n"
            f"🔒 <i>Protected & Ephemeral Video • Auto-deletes in {delete_mins} minutes.</i>"
        )
        eph_params = EphemeralMessageParameters(receiver_user_id=user_id)
        reply_params = _build_reply_params(incoming)

        if media_type == "document":
            sent_msg = await bot.send_document(
                chat_id=chat_id,
                document=file_id,
                caption=caption,
                parse_mode="HTML",
                protect_content=True,
                reply_parameters=reply_params,
                reply_markup=group_native_keyboard(),
                ephemeral_message_parameters=eph_params,
            )
        else:
            sent_msg = await bot.send_video(
                chat_id=chat_id,
                video=file_id,
                caption=caption,
                parse_mode="HTML",
                protect_content=True,
                reply_parameters=reply_params,
                reply_markup=group_native_keyboard(),
                ephemeral_message_parameters=eph_params,
            )

        await db.mark_video_sent(user_id, video)

        eph_id = getattr(sent_msg, "ephemeral_message_id", None)
        await db.log_sent_video_for_deletion(
            chat_id=chat_id,
            sent_message_id=sent_msg.message_id,
            user_id=user_id,
            video=video,
            ephemeral_message_id=eph_id,
        )
        await db.log_user_action(
            user_id,
            "watch_video",
            f"Received group ephemeral video msg_id={video['message_id']} (deletes in {delete_mins}m)",
            "group",
            user_data.get("username", ""),
            user_data.get("full_name", ""),
        )
        return True

    except Exception as e:
        logging.error(f"Group ephemeral video send failed for user {user_id} in chat {chat_id}: {e}")
        await send_ephemeral_text(
            bot=bot,
            chat_id=chat_id,
            user_id=user_id,
            incoming=incoming,
            text=f"❌ Failed to fetch video: <code>{e}</code>",
            reply_markup=group_native_keyboard(),
        )
        return False


async def process_group_start(message: Message, bot: Bot):
    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name
    mention = message.from_user.mention_html()

    user_data, is_new = await db.get_or_register_user(user_id, username, full_name)
    cfg = await db.get_bot_settings()
    daily_free = cfg["daily_free_credits"]

    if is_new:
        await db.log_user_action(user_id, "register", f"Registered in group (+{daily_free} free credits)", "group", username, full_name)
        await send_ephemeral_text(
            bot=bot,
            chat_id=message.chat.id,
            user_id=user_id,
            incoming=message,
            text=(
                f"👋 Welcome {mention}!\n"
                f"You unlocked <b>{daily_free} Free Video(s)</b>. Sending your private ephemeral video now..."
            ),
            reply_markup=group_native_keyboard(),
        )
        await send_protected_ephemeral_video(
            bot=bot,
            chat_id=message.chat.id,
            user_id=user_id,
            mention_html=mention,
            incoming=message,
        )
    else:
        await db.log_user_action(user_id, "start", "Triggered /start in group", "group", username, full_name)
        credits = user_data.get("credits", 0)
        await send_ephemeral_text(
            bot=bot,
            chat_id=message.chat.id,
            user_id=user_id,
            incoming=message,
            text=(
                f"👋 Welcome back {mention}!\n"
                f"🎟 Available Credits: <b>{credits}</b>\n"
                f"🕛 <i>{daily_free} free video(s) & tasks reset daily at 12:00 AM.</i>\n\n"
                "Tap <b>🎬 Get Video</b> below to watch (only visible to you)."
            ),
            reply_markup=group_native_keyboard(),
        )


async def process_group_get_video_button(message: Message, bot: Bot):
    user_id = message.from_user.id
    mention = message.from_user.mention_html()
    await db.get_or_register_user(user_id, message.from_user.username, message.from_user.full_name)

    await send_protected_ephemeral_video(
        bot=bot,
        chat_id=message.chat.id,
        user_id=user_id,
        mention_html=mention,
        incoming=message,
    )


async def process_group_verify_tasks_callback(callback: CallbackQuery, bot: Bot):
    user_id = callback.from_user.id
    username = callback.from_user.username or ""
    full_name = callback.from_user.full_name
    mention = callback.from_user.mention_html()
    pending_tasks = await db.get_pending_tasks_for_user(user_id)

    if not pending_tasks:
        await callback.answer(
            "✅ All active tasks are already completed for today!",
            show_alert=True,
        )
        return

    newly_completed = 0
    total_bonus = 0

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
                awarded = await db.claim_task_bonus(user_id, task)
                if awarded > 0:
                    newly_completed += 1
                    total_bonus += awarded
        except Exception as e:
            logging.warning(f"Group task check failed for {task.get('chat_id')}: {e}")

    if newly_completed > 0:
        await db.log_user_action(
            user_id,
            "complete_task",
            f"Verified {newly_completed} group task(s), earned +{total_bonus} credits",
            "group",
            username,
            full_name,
        )
        updated_user = await db.get_user(user_id)
        new_balance = updated_user.get("credits", 0) if updated_user else total_bonus
        await callback.answer(
            f"🎉 Verified! +{total_bonus} bonus video(s) added! Total: {new_balance}",
            show_alert=False,
        )
        await send_ephemeral_text(
            bot=bot,
            chat_id=callback.message.chat.id,
            user_id=user_id,
            text=(
                f"🎉 {mention}, verified! You earned <b>+{total_bonus} bonus video(s)</b>.\n"
                "Tap <b>🎬 Get Video</b> below to claim your video!"
            ),
            reply_markup=group_native_keyboard(),
        )
    else:
        await callback.answer(
            "❌ Not joined yet!\nJoin the channel/group first, then tap Verify again.",
            show_alert=True,
        )