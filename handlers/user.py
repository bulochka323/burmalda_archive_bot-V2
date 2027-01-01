"""Хендлери для звичайних користувачів: /start, /help, /settings."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database import Database

user_router = Router(name="user")

WELCOME_TEXT = (
    "👋 <b>Вітаю у боті-архіваторі!</b>\n\n"
    "Я вмію зберігати редагування, видалення та медіа з ваших бізнес-чатів "
    "і пересилати їх сюди, у наше особисте листування.\n\n"
    "<b>Як підключити мене до свого акаунту:</b>\n"
    "1️⃣ Відкрийте <i>Налаштування Telegram</i>\n"
    "2️⃣ Перейдіть у <i>Telegram для бізнесу → Чат-боти (Автоматизація чатів)</i>\n"
    "3️⃣ Оберіть цього бота зі списку\n"
    "4️⃣ Обов'язково увімкніть права:\n"
    "   • «Читати повідомлення»\n"
    "   • «Керувати повідомленнями» (для коректної роботи з видаленнями)\n"
    "5️⃣ Підтвердьте підключення\n\n"
    "Після цього я автоматично почну архівувати ваші чати. "
    "Команда /help — довідка, /settings — налаштування сповіщень."
)

HELP_TEXT = (
    "ℹ️ <b>Довідка</b>\n\n"
    "• /start — інструкція з підключення бота до бізнес-акаунту\n"
    "• /settings — увімкнути/вимкнути сповіщення про редагування чи збереження медіа\n\n"
    "Якщо бот не бачить ваші повідомлення — перевірте, чи увімкнено підключення "
    "у <i>Налаштування → Telegram для бізнесу → Чат-боти</i> та чи надано права "
    "на читання повідомлень."
)


def _settings_keyboard(notify_edits: bool, save_media: bool):
    builder = InlineKeyboardBuilder()
    edits_label = "🔔 Сповіщення про редагування: УВІМК" if notify_edits else "🔕 Сповіщення про редагування: ВИМК"
    media_label = "💾 Збереження медіа: УВІМК" if save_media else "🚫 Збереження медіа: ВИМК"
    builder.button(text=edits_label, callback_data="user_settings:toggle_edits")
    builder.button(text=media_label, callback_data="user_settings:toggle_media")
    builder.adjust(1)
    return builder.as_markup()


@user_router.message(CommandStart())
async def cmd_start(message: Message, db: Database) -> None:
    await db.upsert_user(
        message.from_user.id, message.from_user.username, message.from_user.full_name
    )
    await message.answer(WELCOME_TEXT)


@user_router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


@user_router.message(Command("settings"))
async def cmd_settings(message: Message, db: Database) -> None:
    settings = await db.get_settings(message.from_user.id)
    await message.answer(
        "⚙️ <b>Ваші налаштування</b>",
        reply_markup=_settings_keyboard(settings.notify_edits, settings.save_media),
    )


@user_router.callback_query(F.data.startswith("user_settings:"))
async def handle_settings_callback(callback: CallbackQuery, db: Database) -> None:
    field = "notify_edits" if callback.data == "user_settings:toggle_edits" else "save_media"
    await db.toggle_setting(callback.from_user.id, field)
    settings = await db.get_settings(callback.from_user.id)
    await callback.message.edit_reply_markup(
        reply_markup=_settings_keyboard(settings.notify_edits, settings.save_media)
    )
    await callback.answer()
