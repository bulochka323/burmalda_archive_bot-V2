"""
Шар роботи з базою даних (SQLite через aiosqlite) для мультикористувацького
архів-бота.

Таблиці:
- users                : зареєстровані користувачі бота
- settings              : персональні налаштування користувача (сповіщення/медіа)
- business_connections  : мапа business_connection_id -> власник (user_id)
- message_cache         : тимчасова історія повідомлень для детекції edit/delete
- stats                 : лічильники для адмін-статистики (persist між рестартами)
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    full_name   TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    user_id       INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    notify_edits  INTEGER NOT NULL DEFAULT 1,
    save_media    INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS business_connections (
    business_connection_id TEXT PRIMARY KEY,
    owner_user_id           INTEGER NOT NULL,
    is_enabled              INTEGER NOT NULL DEFAULT 1,
    connected_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_cache (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    business_connection_id TEXT NOT NULL,
    chat_id                 INTEGER NOT NULL,
    message_id               INTEGER NOT NULL,
    owner_user_id            INTEGER NOT NULL,
    sender_name               TEXT,
    chat_title                 TEXT,
    text_content                 TEXT,
    media_type                     TEXT,
    media_file_id                   TEXT,
    cached_at                        TEXT NOT NULL,
    UNIQUE(business_connection_id, chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_message_lookup
    ON message_cache(business_connection_id, chat_id, message_id);

CREATE TABLE IF NOT EXISTS stats (
    key   TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
);
"""

DEFAULT_STAT_KEYS = ("messages_total", "edits_total", "deletions_total", "media_total")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class UserSettings:
    notify_edits: bool
    save_media: bool


@dataclass
class CachedMessage:
    text_content: str
    sender_name: str
    chat_title: str
    owner_user_id: int
    media_type: Optional[str] = None
    media_file_id: Optional[str] = None


class Database:
    def __init__(self, path: str = "archive_bot.db"):
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        for key in DEFAULT_STAT_KEYS:
            await self._conn.execute(
                "INSERT OR IGNORE INTO stats (key, value) VALUES (?, 0)", (key,)
            )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database.connect() не було викликано"
        return self._conn

    # ------------------------------------------------------------------ #
    # Користувачі та налаштування
    # ------------------------------------------------------------------ #

    async def upsert_user(self, user_id: int, username: Optional[str], full_name: str) -> None:
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                last_seen = excluded.last_seen
            """,
            (user_id, username, full_name, now, now),
        )
        await self.conn.execute(
            "INSERT OR IGNORE INTO settings (user_id) VALUES (?)", (user_id,)
        )
        await self.conn.commit()

    async def get_settings(self, user_id: int) -> UserSettings:
        cursor = await self.conn.execute(
            "SELECT notify_edits, save_media FROM settings WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return UserSettings(notify_edits=True, save_media=True)
        return UserSettings(notify_edits=bool(row["notify_edits"]), save_media=bool(row["save_media"]))

    async def toggle_setting(self, user_id: int, field: str) -> None:
        assert field in ("notify_edits", "save_media")
        await self.conn.execute(
            f"UPDATE settings SET {field} = 1 - {field} WHERE user_id = ?", (user_id,)
        )
        await self.conn.commit()

    async def count_users(self) -> int:
        cursor = await self.conn.execute("SELECT COUNT(*) AS c FROM users")
        row = await cursor.fetchone()
        return row["c"]

    async def list_recent_users(self, limit: int = 10) -> list[aiosqlite.Row]:
        cursor = await self.conn.execute(
            "SELECT user_id, username, full_name, last_seen FROM users ORDER BY last_seen DESC LIMIT ?",
            (limit,),
        )
        return await cursor.fetchall()

    async def all_user_ids(self) -> list[int]:
        cursor = await self.conn.execute("SELECT user_id FROM users")
        rows = await cursor.fetchall()
        return [row["user_id"] for row in rows]

    # ------------------------------------------------------------------ #
    # Бізнес-з'єднання
    # ------------------------------------------------------------------ #

    async def upsert_business_connection(
        self, business_connection_id: str, owner_user_id: int, is_enabled: bool
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO business_connections (business_connection_id, owner_user_id, is_enabled, connected_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(business_connection_id) DO UPDATE SET
                owner_user_id = excluded.owner_user_id,
                is_enabled = excluded.is_enabled
            """,
            (business_connection_id, owner_user_id, int(is_enabled), _now_iso()),
        )
        await self.conn.commit()

    async def get_owner_by_connection(self, business_connection_id: str) -> Optional[int]:
        cursor = await self.conn.execute(
            "SELECT owner_user_id FROM business_connections WHERE business_connection_id = ? AND is_enabled = 1",
            (business_connection_id,),
        )
        row = await cursor.fetchone()
        return row["owner_user_id"] if row else None

    async def count_connections(self) -> int:
        cursor = await self.conn.execute(
            "SELECT COUNT(*) AS c FROM business_connections WHERE is_enabled = 1"
        )
        row = await cursor.fetchone()
        return row["c"]

    # ------------------------------------------------------------------ #
    # Кеш повідомлень (для детекції редагувань/видалень)
    # ------------------------------------------------------------------ #

    async def cache_message(
        self,
        business_connection_id: str,
        chat_id: int,
        message_id: int,
        owner_user_id: int,
        sender_name: str,
        chat_title: str,
        text_content: str,
        media_type: Optional[str] = None,
        media_file_id: Optional[str] = None,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO message_cache
                (business_connection_id, chat_id, message_id, owner_user_id, sender_name, chat_title,
                 text_content, media_type, media_file_id, cached_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(business_connection_id, chat_id, message_id) DO UPDATE SET
                sender_name = excluded.sender_name,
                chat_title = excluded.chat_title,
                text_content = excluded.text_content,
                media_type = excluded.media_type,
                media_file_id = excluded.media_file_id,
                cached_at = excluded.cached_at
            """,
            (
                business_connection_id, chat_id, message_id, owner_user_id, sender_name,
                chat_title, text_content, media_type, media_file_id, _now_iso(),
            ),
        )
        await self.conn.commit()

    async def get_cached_message(
        self, business_connection_id: str, chat_id: int, message_id: int
    ) -> Optional[CachedMessage]:
        cursor = await self.conn.execute(
            """
            SELECT text_content, sender_name, chat_title, owner_user_id, media_type, media_file_id
            FROM message_cache
            WHERE business_connection_id = ? AND chat_id = ? AND message_id = ?
            """,
            (business_connection_id, chat_id, message_id),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return CachedMessage(
            text_content=row["text_content"] or "",
            sender_name=row["sender_name"] or "",
            chat_title=row["chat_title"] or "",
            owner_user_id=row["owner_user_id"],
            media_type=row["media_type"],
            media_file_id=row["media_file_id"],
        )

    async def delete_cached_message(
        self, business_connection_id: str, chat_id: int, message_id: int
    ) -> None:
        await self.conn.execute(
            "DELETE FROM message_cache WHERE business_connection_id = ? AND chat_id = ? AND message_id = ?",
            (business_connection_id, chat_id, message_id),
        )
        await self.conn.commit()

    async def cleanup_expired_cache(self, ttl_seconds: int) -> int:
        cutoff = datetime.fromtimestamp(time.time() - ttl_seconds, tz=timezone.utc).isoformat()
        cursor = await self.conn.execute(
            "DELETE FROM message_cache WHERE cached_at < ?", (cutoff,)
        )
        await self.conn.commit()
        return cursor.rowcount

    async def cache_size(self) -> int:
        cursor = await self.conn.execute("SELECT COUNT(*) AS c FROM message_cache")
        row = await cursor.fetchone()
        return row["c"]

    # ------------------------------------------------------------------ #
    # Статистика
    # ------------------------------------------------------------------ #

    async def increment_stat(self, key: str, by: int = 1) -> None:
        await self.conn.execute(
            "UPDATE stats SET value = value + ? WHERE key = ?", (by, key)
        )
        await self.conn.commit()

    async def get_stats(self) -> dict[str, int]:
        cursor = await self.conn.execute("SELECT key, value FROM stats")
        rows = await cursor.fetchall()
        return {row["key"]: row["value"] for row in rows}

    # ------------------------------------------------------------------ #
    # Службове
    # ------------------------------------------------------------------ #

    def file_size_bytes(self) -> int:
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0
