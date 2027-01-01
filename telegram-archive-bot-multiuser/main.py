"""
Точка входу мультикористувацького бота-архіватора на Telegram Business API.

Запускає одночасно:
- aiogram polling (обробка business_message / edited_business_message / ін.)
- легкий aiohttp веб-сервер з GET /health для keep-alive пінгів (cron-job.org)
- фонове завдання очищення застарілого кешу повідомлень у БД
"""

from __future__ import annotations

import asyncio
import logging
import os

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from dotenv import load_dotenv

load_dotenv()  # має виконатись ДО імпорту handlers, бо admin.py читає ADMIN_ID при імпорті

from database import Database  # noqa: E402
from handlers import admin_router, business_router, user_router  # noqa: E402

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID_RAW = os.getenv("ADMIN_ID")
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", "archive_bot.db")
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", str(24 * 60 * 60)))

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задано в змінних оточення (.env)")
if not ADMIN_ID_RAW:
    raise RuntimeError("ADMIN_ID не задано в змінних оточення (.env)")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("archive_bot.main")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

dp.include_router(admin_router)   # admin — першим, щоб /admin не перехопили інші хендлери
dp.include_router(user_router)
dp.include_router(business_router)

db = Database(DB_PATH)


# --------------------------------------------------------------------------- #
# Фонові завдання
# --------------------------------------------------------------------------- #

async def periodic_cache_cleanup() -> None:
    while True:
        await asyncio.sleep(3600)  # раз на годину
        try:
            removed = await db.cleanup_expired_cache(CACHE_TTL_SECONDS)
            if removed:
                logger.info("Очищено %s застарілих записів кешу", removed)
        except Exception:
            logger.exception("Помилка під час очищення кешу")


# --------------------------------------------------------------------------- #
# Keep-alive веб-сервер
# --------------------------------------------------------------------------- #

async def health_check(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


def build_web_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health_check)
    return app


async def run_web_server() -> None:
    app = build_web_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=PORT)
    await site.start()
    logger.info("Keep-alive веб-сервер запущено на порту %s (GET /health)", PORT)
    await asyncio.Event().wait()


# --------------------------------------------------------------------------- #
# Точка входу
# --------------------------------------------------------------------------- #

async def main() -> None:
    logger.info("Ініціалізація бази даних (%s)...", DB_PATH)
    await db.connect()

    logger.info("Запуск бота...")
    try:
        await asyncio.gather(
            run_web_server(),
            periodic_cache_cleanup(),
            dp.start_polling(bot, db=db),
        )
    finally:
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот зупинено.")