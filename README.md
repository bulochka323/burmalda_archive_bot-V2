# Мультикористувацький архів-бот (Telegram Business API)

Бот на **aiogram 3.x** + **SQLite (aiosqlite)**, що дозволяє БУДЬ-ЯКОМУ
користувачу підключити свій бізнес-акаунт Telegram і отримувати архів
редагувань, видалень та медіа зі своїх бізнес-чатів у приватні повідомлення
з ботом.

## Структура проєкту

```
.
├── main.py                 # точка входу: бот, веб-сервер, БД
├── database.py              # aiosqlite: таблиці, CRUD
├── handlers/
│   ├── __init__.py
│   ├── business.py          # business_message / edited / deleted / connection
│   ├── user.py               # /start, /help, /settings
│   └── admin.py               # /admin: статистика, користувачі, розсилка, статус
├── requirements.txt
├── .env.example
├── .env                       # локальні секрети (НЕ комітити)
├── .gitignore
└── README.md
```

## Як це працює

1. Користувач пише `/start` боту — реєструється в таблиці `users`.
2. Користувач підключає бота у своєму Telegram Business (див. інструкцію
   нижче) → приходить update `business_connection`, ми зберігаємо мапінг
   `business_connection_id → user_id` у таблиці `business_connections`.
3. Усі подальші `business_message` / `edited_business_message` /
   `deleted_business_messages` з цим `business_connection_id` автоматично
   прив'язуються до відповідного власника і надсилаються саме йому.
   При видаленні повідомлення бот шукає його в кеші й, якщо там було
   фото/відео/голосове, надсилає власнику сам файл (не лише текст) із
   підписом `🗑 Видалено фото/повідомлення в чаті: [Ім'я відправника]`.

> Бот **не** перехоплює одноразові ("view once" / self-destructing) фото
> та відео. Ця функція навмисно не реалізована: одноразовий перегляд —
> механізм консенсусу відправника, і його автоматичне обходження без
> відома людини за межами цього проєкту не підтримується.
4. Тимчасова історія повідомлень (для порівняння "було/стало") зберігається
   в таблиці `message_cache` і періодично чиститься за TTL (24 год за
   замовчуванням, налаштовується через `CACHE_TTL_SECONDS`).

## 1. Увімкнення Business Mode у @BotFather

1. Напишіть [@BotFather](https://t.me/BotFather) → `/mybots` → виберіть
   вашого бота.
2. Bot Settings → **Business Mode** (або команда `/setbusiness` → виберіть
   бота).
3. Увімкніть можливість підключення бота до бізнес-акаунтів.
4. (Опційно) `/setbusinessintro`, `/setbusinesscommands` — щоб налаштувати
   вітальний текст і список команд саме для бізнес-режиму.

Без цього кроку користувачі не зможуть підключити бота у своєму
Telegram для бізнесу.

## 2. Локальний запуск

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Заповніть `.env`:

```
BOT_TOKEN=токен_від_BotFather
ADMIN_ID=ваш_числовий_telegram_id
```

Запуск:

```bash
python main.py
```

При першому запуску `database.py` автоматично створить файл SQLite
(`archive_bot.db`) і всі потрібні таблиці.

## 3. Публікація на GitHub без ризику злити токен

```bash
git init
git status          # .env і *.db НЕ повинні з'являтись у списку — .gitignore це гарантує
git add main.py database.py handlers requirements.txt .env.example .gitignore README.md
git commit -m "Initial commit"
git branch -M main
git remote add origin https://github.com/<ваш_логін>/<репозиторій>.git
git push -u origin main
```

Якщо токен випадково потрапив у коміт — негайно перевипустіть його через
`@BotFather` (`/revoke`) і видаліть з історії git (`git filter-repo` або
BFG Repo-Cleaner).

## 4. Розгортання на Render / Koyeb

### Render
1. New → Web Service → підключіть репозиторій.
2. **Build Command:** `pip install -r requirements.txt`
3. **Start Command:** `python main.py`
4. **Environment Variables:**
   - `BOT_TOKEN` = токен бота
   - `ADMIN_ID` = ваш Telegram ID
   - (опційно) `DB_PATH`, `CACHE_TTL_SECONDS`
5. Deploy → отримаєте домен виду `https://your-app.onrender.com`.

> ⚠️ Безкоштовний план Render/Koyeb має **ефемерну файлову систему** — при
> редеплої або перезапуску контейнера файл `archive_bot.db` може
> обнулитися. Для довготривалого зберігання розгляньте платний диск
> (Render Persistent Disk) або зовнішню БД (наприклад, Turso/LibSQL) — у
> межах цього завдання SQLite підходить для тимчасового архіву/MVP.

### Koyeb
1. Create App → GitHub → виберіть репозиторій.
2. Runtime: Python (Buildpack), Run command: `python main.py`.
3. Ті самі змінні оточення у вкладці **Environment variables**.
4. Deploy — отримаєте публічний URL.

## 5. Налаштування безкоштовного ping (cron-job.org)

1. Зареєструйтесь на [cron-job.org](https://cron-job.org).
2. Create Cronjob:
   - **URL:** `https://your-app.onrender.com/health`
   - **Schedule:** кожні 10–14 хвилин
3. Збережіть — це утримуватиме контейнер активним 24/7.

## 6. Як користувачі підключають свій акаунт

Це вже описано в команді `/start` бота, коротко:

1. Налаштування Telegram → **Telegram для бізнесу** → **Чат-боти
   (Автоматизація чатів)**.
2. Обрати цього бота.
3. Увімкнути права **«Читати повідомлення»** та **«Керувати
   повідомленнями»**.
4. Підтвердити — бот одразу надішле повідомлення про успішне підключення.

## Примітка щодо приватності

Бот архівує повідомлення (включно з редагуваннями та видаленнями)
співрозмовників у підключених бізнес-чатах користувачів. Кожен власник
акаунту, що підключає бота, відповідає за дотримання застосовного
законодавства щодо повідомлення своїх співрозмовників про архівацію
листування у своїй юрисдикції.
