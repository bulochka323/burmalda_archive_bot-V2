"""Адмін-панель, доступна лише користувачу з ID == ADMIN_ID."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database import Database

logger = logging.getLogger("archive_bot.admin")

admin_router = Router(name="admin")

ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

START_TIME = time.monotonic()


class BroadcastStates(StatesGroup):
    waiting_for_text = State()


def _is_admin(user_id: int | None) -> bool:
    return user_id is not None and user_id == ADMIN_ID


def _main_admin_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 Статистика", callback_data="admin:stats")
    builder.button(text="👥 Користувачі", callback_data="admin:users")
    builder.button(text="📢 Розсилка", callback_data="admin:broadcast")
    builder.button(text="🟢 Статус", callback_data="admin:status")
    builder.adjust(2, 2)
    return builder.as_markup()


def _back_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⬅️ Назад", callback_data="admin:back")
    return builder.as_markup()


def _format_uptime() -> str:
    seconds = int(time.monotonic() - START_TIME)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days} дн.")
    if hours or days:
        parts.append(f"{hours} год")
    parts.append(f"{minutes} хв {seconds} с")
    return " ".join(parts)


def _format_bytes(size: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} ТБ"


@admin_router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    if not _is_admin(message.from_user.id if message.from_user else None):
        return  # повне ігнорування для не-адмінів
    await message.answer("🛠 <b>Адмін-панель</b>", reply_markup=_main_admin_keyboard())


@admin_router.callback_query(F.data.startswith("admin:"))
async def handle_admin_callbacks(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer()
        return

    data = callback.data

    if data == "admin:stats":
        stats = await db.get_stats()
        users_count = await db.count_users()
        connections_count = await db.count_connections()
        text = (
            "📊 <b>Загальна статистика</b>\n\n"
            f"Користувачів: {users_count}\n"
            f"Активних бізнес-з'єднань: {connections_count}\n"
            f"Оброблено повідомлень: {stats.get('messages_total', 0)}\n"
            f"Виявлено редагувань: {stats.get('edits_total', 0)}\n"
            f"Виявлено видалень: {stats.get('deletions_total', 0)}\n"
            f"Переслано медіафайлів: {stats.get('media_total', 0)}"
        )
        await callback.message.edit_text(text, reply_markup=_main_admin_keyboard())

    elif data == "admin:users":
        users = await db.list_recent_users(limit=10)
        if not users:
            text = "👥 Користувачів поки немає."
        else:
            lines = ["👥 <b>Останні активні користувачі:</b>\n"]
            for row in users:
                uname = f"@{row['username']}" if row["username"] else "—"
                lines.append(f"• {row['full_name']} ({uname}), id={row['user_id']}")
            text = "\n".join(lines)
        await callback.message.edit_text(text, reply_markup=_main_admin_keyboard())

    elif data == "admin:broadcast":
        await state.set_state(BroadcastStates.waiting_for_text)
        await callback.message.edit_text(
            "📢 Надішліть текст повідомлення для розсилки всім користувачам.\n"
            "Щоб скасувати, надішліть /cancel.",
            reply_markup=_back_keyboard(),
        )

    elif data == "admin:status":
        text = (
            "🟢 <b>Статус бота</b>\n\n"
            f"Uptime: {_format_uptime()}\n"
            f"Розмір БД: {_format_bytes(db.file_size_bytes())}\n"
            f"Розмір кешу повідомлень: {await db.cache_size()} записів\n"
            f"Час сервера (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}"
        )
        await callback.message.edit_text(text, reply_markup=_main_admin_keyboard())

    elif data == "admin:back":
        await state.clear()
        await callback.message.edit_text("🛠 <b>Адмін-панель</b>", reply_markup=_main_admin_keyboard())

    await callback.answer()


@admin_router.message(Command("cancel"), BroadcastStates.waiting_for_text)
async def cancel_broadcast(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    await state.clear()
    await message.answer("Розсилку скасовано.", reply_markup=_main_admin_keyboard())


@admin_router.message(BroadcastStates.waiting_for_text)
async def process_broadcast(message: Message, db: Database, bot: Bot, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return

    await state.clear()
    user_ids = await db.all_user_ids()

    sent, failed = 0, 0
    status_message = await message.answer(f"📢 Розсилка розпочата для {len(user_ids)} користувачів...")

    for user_id in user_ids:
        try:
            await message.copy_to(chat_id=user_id)
            sent += 1
        except Exception:
            failed += 1
            logger.warning("Не вдалося надіслати розсилку користувачу %s", user_id)
        await asyncio.sleep(0.05)  # м'який рейт-ліміт, щоб не впертись у Flood control

    await status_message.edit_text(
        f"📢 Розсилку завершено.\nУспішно: {sent}\nНе вдалося: {failed}"
    )
