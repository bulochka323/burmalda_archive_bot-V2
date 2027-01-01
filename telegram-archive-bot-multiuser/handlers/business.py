"""
Хендлери Telegram Business API ("Автоматизація чатів").
Збереження видалених, редагованих та одноразових медіафайлів.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime

from aiogram import Bot, Router
from aiogram.types import BusinessConnection, Message, FSInputFile

from database import Database

logger = logging.getLogger("archive_bot.business")

business_router = Router(name="business")

SAVE_DIR = os.getenv("MEDIA_SAVE_DIR", "./saved_media")
os.makedirs(SAVE_DIR, exist_ok=True)

MEDIA_SEND_METHODS = {
    "photo": ("send_photo", "photo"),
    "video": ("send_video", "video"),
    "video_note": ("send_video_note", "video_note"),
    "voice": ("send_voice", "voice"),
    "audio": ("send_audio", "audio"),
    "document": ("send_document", "document"),
    "sticker": ("send_sticker", "sticker"),
    "animation": ("send_animation", "animation"),
}


def _display_name(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "Невідомий"
    if user.username:
        return f"{user.full_name} (@{user.username})"
    return user.full_name


def _chat_title(message: Message) -> str:
    chat = message.chat
    return chat.title or chat.full_name or f"chat_{chat.id}"


def _extract_media_info(message: Message) -> tuple[str | None, str | None]:
    """Витягує тип та file_id медіафайлу з повідомлення."""
    if message.photo:
        return "photo", message.photo[-1].file_id
    if message.video:
        return "video", message.video.file_id
    if message.video_note:
        return "video_note", message.video_note.file_id
    if message.voice:
        return "voice", message.voice.file_id
    if message.audio:
        return "audio", message.audio.file_id
    if message.document:
        return "document", message.document.file_id
    if message.sticker:
        return "sticker", message.sticker.file_id
    if message.animation:
        return "animation", message.animation.file_id
    return None, None


async def _download_file_to_disk(bot: Bot, file_id: str, media_type: str, msg_id: int) -> str | None:
    """Завантажує файл на диск сервера."""
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    ext_map = {
        "photo": "jpg", "video": "mp4", "video_note": "mp4",
        "voice": "ogg", "audio": "mp3", "document": "bin",
        "sticker": "webp", "animation": "mp4"
    }
    ext = ext_map.get(media_type, "file")
    filename = f"{media_type}_{msg_id}_{timestamp}.{ext}"
    dest_path = os.path.join(SAVE_DIR, filename)

    try:
        file = await bot.get_file(file_id)
        await bot.download_file(file.file_path, dest_path)
        return dest_path
    except Exception:
        logger.exception("Не вдалося скачати файл msg_id=%s", msg_id)
        return None


async def _send_media_to_owner(
    bot: Bot,
    owner_id: int,
    media_type: str,
    file_payload: str | FSInputFile,
    caption: str,
) -> bool:
    """Надсилає медіа користувачу у приватні повідомлення бота."""
    method_name, kwarg_name = MEDIA_SEND_METHODS.get(media_type, ("send_document", "document"))
    send_method = getattr(bot, method_name)
    try:
        await send_method(chat_id=owner_id, **{kwarg_name: file_payload}, caption=caption)
        return True
    except Exception:
        logger.exception("Помилка відправки медіа (%s) власнику %s", media_type, owner_id)
        return False


@business_router.business_connection()
async def handle_business_connection(event: BusinessConnection, bot: Bot, db: Database) -> None:
    owner_id = event.user_chat_id
    await db.upsert_user(owner_id, event.user.username, event.user.full_name)
    await db.upsert_business_connection(event.id, owner_id, event.is_enabled)

    if event.is_enabled:
        text = (
            "✅ <b>Підключення активне!</b>\n\n"
            "Тепер бот стежить за вашими чатами. Видалені повідомлення, медіа "
            "та одноразові фото (через відповідь) будуть приходити сюди."
        )
    else:
        text = "⚠️ З'єднання з бізнес-акаунтом вимкнено."

    try:
        await bot.send_message(chat_id=owner_id, text=text)
    except Exception:
        logger.exception("Не вдалося надіслати статус з'єднання %s", owner_id)


@business_router.business_message()
async def handle_business_message(message: Message, bot: Bot, db: Database) -> None:
    if not message.business_connection_id:
        logger.warning("Отримано повідомлення без business_connection_id")
        return

    owner_id = await db.get_owner_by_connection(message.business_connection_id)
    if owner_id is None:
        logger.warning(
            "⚠️ НЕЗНАЙОМЕ З'ЄДНАННЯ (%s)! Перепідключи бота в налаштуваннях Telegram Business.",
            message.business_connection_id
        )
        return

    logger.info("📩 Отримано нове бізнес-повідомлення msg_id=%s від %s", message.message_id, _display_name(message))
    await db.increment_stat("messages_total")

    # -------------------------------------------------------------------
    # 1. ПЕРЕВІРКА ВІДПОВІДІ НА ОДНОРАЗОВЕ МЕДІА (СВАЙП)
    # -------------------------------------------------------------------
    if message.reply_to_message:
        replied_msg = message.reply_to_message
        logger.info("↩️ Виявлено відповідь (reply) на повідомлення msg_id=%s", replied_msg.message_id)

        # Перевіряємо, чи є медіа в повідомленні, на яке відповіли
        r_type, r_file_id = _extract_media_info(replied_msg)
        logger.info("Результат витягування медіа з reply: type=%s, file_id=%s", r_type, r_file_id)

        if r_type and r_file_id:
            local_path = await _download_file_to_disk(bot, r_file_id, r_type, replied_msg.message_id)
            payload = FSInputFile(local_path) if local_path else r_file_id

            sender = _display_name(replied_msg)
            caption = (
                f"💾 <b>Сохранено одноразовое фото/видео (через ответ)</b>\n\n"
                f"<b>От:</b> {sender}"
            )
            sent = await _send_media_to_owner(bot, owner_id, r_type, payload, caption)
            logger.info("Статус відправки одноразового медіа в ЛС: %s", sent)
        else:
            logger.warning("У повідомленні, на яке відповіли, Telegram не передав photo/video object!")

    # -------------------------------------------------------------------
    # 2. КЕШУВАННЯ ТА ЗБЕРЕЖЕННЯ ЗВИЧАЙНИХ ПОВІДОМЛЕНЬ
    # -------------------------------------------------------------------
    text_content = message.text or message.caption or ""
    media_type, media_file_id = _extract_media_info(message)

    local_path = None
    if media_type and media_file_id:
        local_path = await _download_file_to_disk(bot, media_file_id, media_type, message.message_id)

    cache_file = local_path if local_path else media_file_id

    await db.cache_message(
        business_connection_id=message.business_connection_id,
        chat_id=message.chat.id,
        message_id=message.message_id,
        owner_user_id=owner_id,
        sender_name=_display_name(message),
        chat_title=_chat_title(message),
        text_content=text_content,
        media_type=media_type,
        media_file_id=cache_file,
    )

    settings = await db.get_settings(owner_id)
    if settings.save_media and media_type is not None:
        payload = FSInputFile(local_path) if local_path else media_file_id
        caption = f"📎 <b>Збережено {media_type}</b>\n<b>Від:</b> {_display_name(message)}"
        if await _send_media_to_owner(bot, owner_id, media_type, payload, caption):
            await db.increment_stat("media_total")


@business_router.edited_business_message()
async def handle_edited_business_message(message: Message, bot: Bot, db: Database) -> None:
    if not message.business_connection_id:
        return

    owner_id = await db.get_owner_by_connection(message.business_connection_id)
    if owner_id is None:
        return

    cached = await db.get_cached_message(
        message.business_connection_id, message.chat.id, message.message_id
    )
    new_text = message.text or message.caption or ""
    settings = await db.get_settings(owner_id)

    if settings.notify_edits and cached is not None and cached.text_content != new_text:
        await db.increment_stat("edits_total")
        notification = (
            f"✏️ <b>Сообщение отредактировано</b>\n\n"
            f"<b>Было:</b> {cached.text_content or '—'}\n"
            f"<b>Стало:</b> {new_text or '—'}\n\n"
            f"<b>От:</b> {cached.sender_name}"
        )
        try:
            await bot.send_message(chat_id=owner_id, text=notification)
        except Exception:
            logger.exception("Не вдалося надіслати сповіщення про редагування %s", owner_id)

    media_type, media_file_id = _extract_media_info(message)
    if not media_type and cached:
        media_type, media_file_id = cached.media_type, cached.media_file_id

    await db.cache_message(
        business_connection_id=message.business_connection_id,
        chat_id=message.chat.id,
        message_id=message.message_id,
        owner_user_id=owner_id,
        sender_name=_display_name(message),
        chat_title=_chat_title(message),
        text_content=new_text,
        media_type=media_type,
        media_file_id=media_file_id,
    )


# -------------------------------------------------------------------
# 3. ВІДСТЕЖЕННЯ ВИДАЛЕНИХ ПОВІДОМЛЕНЬ
# -------------------------------------------------------------------
if hasattr(business_router, "deleted_business_messages"):

    @business_router.deleted_business_messages()
    async def handle_deleted_business_messages(event, bot: Bot, db: Database) -> None:
        business_connection_id = event.business_connection_id
        owner_id = await db.get_owner_by_connection(business_connection_id)
        if owner_id is None:
            return

        for message_id in event.message_ids:
            cached = await db.get_cached_message(business_connection_id, event.chat.id, message_id)

            if cached is not None:
                sender = cached.sender_name or "Невідомо"
                old_text = cached.text_content
                media_type, media_file_id = cached.media_type, cached.media_file_id
            else:
                sender = "Невідомо"
                old_text = None
                media_type, media_file_id = None, None

            await db.increment_stat("deletions_total")

            # Якщо це було медіаповідомлення
            if media_type and media_file_id:
                caption = f"🗑 <b>Сообщение удалено</b>\n\n"
                if old_text:
                    caption += f"{old_text}\n\n"
                caption += f"<b>От:</b> {sender}"

                payload = FSInputFile(media_file_id) if os.path.exists(str(media_file_id)) else media_file_id
                sent = await _send_media_to_owner(bot, owner_id, media_type, payload, caption)

                if not sent:
                    try:
                        await bot.send_message(chat_id=owner_id, text=caption)
                    except Exception:
                        logger.exception("Не вдалося надіслати сповіщення власнику %s", owner_id)
            else:
                # Звичайне текстове повідомлення
                notification = (
                    f"🗑 <b>Сообщение удалено</b>\n\n"
                    f"{old_text or '(без текста)'}\n\n"
                    f"<b>От:</b> {sender}"
                )
                try:
                    await bot.send_message(chat_id=owner_id, text=notification)
                except Exception:
                    logger.exception("Не вдалося надіслати сповіщення власнику %s", owner_id)

            await db.delete_cached_message(business_connection_id, event.chat.id, message_id)