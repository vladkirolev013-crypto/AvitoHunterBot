import asyncio
import random
import sqlite3
import requests
import time
from datetime import datetime
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from bs4 import BeautifulSoup
import logging
from io import StringIO
import sys

# ========== НАСТРОЙКИ ==========
TOKEN = "8765592284:AAFBd9UL8ld_KxxpFdj20aZvu4u2CLO2Ogk"
ADMIN_ID = 8746212340  # ТВОЙ TELEGRAM ID

bot = Bot(token=TOKEN)
dp = Dispatcher()

# ========== ЛОГИРОВАНИЕ В ПАМЯТЬ ==========
log_storage = []

def add_log(text):
    """Сохраняет лог в память с временем"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    log_entry = f"[{timestamp}] {text}"
    log_storage.append(log_entry)
    # Храним только последние 100 логов
    if len(log_storage) > 100:
        log_storage.pop(0)
    print(log_entry)

# ========== БАЗА ДАННЫХ ==========
conn = sqlite3.connect("avito_bot.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER UNIQUE,
    username TEXT,
    registered_at TEXT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    keyword TEXT,
    city TEXT,
    min_price INTEGER,
    max_price INTEGER,
    is_active INTEGER DEFAULT 1,
    created_at TEXT,
    FOREIGN KEY(chat_id) REFERENCES users(chat_id)
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS seen_ads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id TEXT UNIQUE,
    query_id INTEGER,
    seen_at TEXT,
    FOREIGN KEY(query_id) REFERENCES queries(id)
)
""")
conn.commit()
add_log("✅ База данных готова")

# ========== КЛАВИАТУРЫ ==========
def main_menu():
    buttons = [
        [InlineKeyboardButton(text="➕ Добавить поиск", callback_data="add_query")],
        [InlineKeyboardButton(text="📋 Мои поиски", callback_data="my_queries")],
        [InlineKeyboardButton(text="⏹ Остановить поиск", callback_data="stop_query")],
        [InlineKeyboardButton(text="📊 Логи", callback_data="show_logs")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ========== ПАРСИНГ AVITO ==========
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
]

def parse_avito(keyword, city=None, min_price=None, max_price=None):
    base_url = "https://www.avito.ru"
    if city:
        url = f"{base_url}/{city}?q={keyword}"
    else:
        url = f"{base_url}/rossiya?q={keyword}"

    if min_price:
        url += f"&p={min_price}"
    if max_price:
        url += f"&pmax={max_price}"

    headers = {"User-Agent": random.choice(USER_AGENTS)}

    try:
        time.sleep(random.uniform(2, 5))
        response = requests.get(url, headers=headers, timeout=15)

        if "captcha" in response.text.lower():
            add_log("⚠️ Обнаружена капча")
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        items = soup.find_all("div", class_="iva-item-content")
        result = []

        for item in items[:5]:
            title_tag = item.find("a", class_="iva-item-title")
            price_tag = item.find("span", class_="price-text")
            link_tag = item.find("a", class_="iva-item-title")
            photo_tag = item.find("img", class_="photo-image")
            ad_id = item.get("data-item-id")

            if title_tag and price_tag and link_tag:
                result.append({
                    "id": ad_id or str(hash(link_tag.get("href", ""))),
                    "title": title_tag.get_text(strip=True),
                    "price": price_tag.get_text(strip=True),
                    "link": "https://avito.ru" + link_tag.get("href", ""),
                    "photo": photo_tag.get("src") if photo_tag else None,
                })
        return result

    except Exception as e:
        add_log(f"❌ Ошибка парсинга: {e}")
        return []

# ========== ВРЕМЕННОЕ ХРАНИЛИЩЕ ==========
user_data = {}

# ========== ХЭНДЛЕРЫ ==========
@dp.message(Command("start"))
async def start(message: types.Message):
    chat_id = message.chat.id
    username = message.from_user.username or "Unknown"

    cursor.execute("INSERT OR IGNORE INTO users (chat_id, username, registered_at) VALUES (?, ?, ?)",
                   (chat_id, username, datetime.now().isoformat()))
    conn.commit()

    add_log(f"🔵 Пользователь @{username} ({chat_id}) запустил бота")
    await message.answer(
        "🚀 Привет! Я бот для мониторинга Avito.\n\n"
        "Нажми '➕ Добавить поиск' и введи запрос.\n"
        "Нажми '📊 Логи' чтобы увидеть последние логи.",
        reply_markup=main_menu()
    )

# ========== КОМАНДА /LOGS (ТОЛЬКО ДЛЯ АДМИНА) ==========
@dp.message(Command("logs"))
async def get_logs(message: types.Message):
    if message.chat.id != ADMIN_ID:
        await message.answer("⛔ Доступ запрещён")
        return

    if not log_storage:
        await message.answer("📭 Логов пока нет")
        return

    # Берём последние 10 логов
    last_logs = log_storage[-10:]
    text = "📋 **Последние 10 логов:**\n\n"
    text += "\n".join(last_logs)

    # Если текст слишком длинный, отправляем файлом
    if len(text) > 4000:
        await message.answer_document(
            types.BufferedInputFile(
                "\n".join(log_storage[-50:]).encode(),
                filename="logs.txt"
            ),
            caption="📋 Последние 50 логов"
        )
    else:
        await message.answer(text)

# ========== ОБРАБОТЧИК КНОПКИ "ЛОГИ" ==========
@dp.callback_query(F.data == "show_logs")
async def show_logs_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return

    if not log_storage:
        await callback.message.edit_text("📭 Логов пока нет")
        await callback.answer()
        return

    last_logs = log_storage[-10:]
    text = "📋 **Последние 10 логов:**\n\n"
    text += "\n".join(last_logs)

    await callback.message.edit_text(text, reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "add_query")
async def add_query_start(callback: types.CallbackQuery):
    chat_id = callback.from_user.id
    user_data[chat_id] = {"step": "keyword"}
    add_log(f"➕ Пользователь {chat_id} начал добавлять поиск")
    await callback.message.edit_text("🔍 Введите ключевое слово (например, iPhone 14):")
    await callback.answer()

@dp.message()
async def handle_steps(message: types.Message):
    chat_id = message.chat.id
    text = message.text.strip()

    if chat_id not in user_data:
        return

    step = user_data[chat_id].get("step")

    if step == "keyword":
        if len(text) < 2:
            await message.answer("❌ Слишком короткое слово. Введите минимум 2 символа.")
            return
        user_data[chat_id]["keyword"] = text
        user_data[chat_id]["step"] = "city"
        await message.answer("📍 Введите город (или 'пропустить' для поиска по всей России):")

    elif step == "city":
        city = None if text.lower() == "пропустить" else text
        user_data[chat_id]["city"] = city
        user_data[chat_id]["step"] = "min_price"
        await message.answer("💰 Введите минимальную цену (или 0 для пропуска):")

    elif step == "min_price":
        try:
            min_price = int(text)
            user_data[chat_id]["min_price"] = min_price if min_price > 0 else None
            user_data[chat_id]["step"] = "max_price"
            await message.answer("💰 Введите максимальную цену (или 0 для пропуска):")
        except ValueError:
            await message.answer("❌ Введите число!")

    elif step == "max_price":
        try:
            max_price = int(text)
            data = user_data[chat_id]

            cursor.execute("""
                INSERT INTO queries (chat_id, keyword, city, min_price, max_price, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (chat_id, data['keyword'], data['city'], data['min_price'],
                  max_price if max_price > 0 else None, datetime.now().isoformat()))
            conn.commit()

            add_log(f"✅ Пользователь {chat_id} добавил поиск: {data['keyword']}")

            del user_data[chat_id]

            await message.answer(
                f"✅ Поиск добавлен!\n\n"
                f"🔍 Запрос: {data['keyword']}\n"
                f"📍 Город: {data['city'] or 'Россия'}\n"
                f"💰 Цена: от {data['min_price'] or '0'} до {max_price or '∞'}",
                reply_markup=main_menu()
            )
        except ValueError:
            await message.answer("❌ Введите число!")

@dp.callback_query(F.data == "my_queries")
async def show_queries(callback: types.CallbackQuery):
    chat_id = callback.from_user.id
    cursor.execute("SELECT id, keyword, city, min_price, max_price FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
    queries = cursor.fetchall()

    if not queries:
        await callback.message.edit_text("📭 У вас нет активных поисков.", reply_markup=main_menu())
        await callback.answer()
        return

    text = "📋 Ваши активные поиски:\n\n"
    for q in queries:
        text += f"🔹 {q[1]} | {q[2] or 'Россия'} | {q[3] or '0'} - {q[4] or '∞'}\n"

    await callback.message.edit_text(text, reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "stop_query")
async def stop_query_start(callback: types.CallbackQuery):
    chat_id = callback.from_user.id
    cursor.execute("SELECT id, keyword FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
    queries = cursor.fetchall()

    if not queries:
        await callback.message.edit_text("📭 Нет активных поисков для остановки.", reply_markup=main_menu())
        await callback.answer()
        return

    buttons = []
    for q in queries:
        buttons.append([InlineKeyboardButton(text=f"⏹ {q[1]}", callback_data=f"stop_{q[0]}")])

    await callback.message.edit_text(
        "Выберите поиск для остановки:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("stop_"))
async def stop_query_confirm(callback: types.CallbackQuery):
    q_id = int(callback.data.split("_")[1])
    cursor.execute("UPDATE queries SET is_active = 0 WHERE id = ?", (q_id,))
    conn.commit()

    add_log(f"⏹ Пользователь {callback.from_user.id} остановил поиск ID {q_id}")
    await callback.message.edit_text("✅ Поиск остановлен.", reply_markup=main_menu())
    await callback.answer()

# ========== ФОНОВЫЙ ПРОЦЕСС ==========
async def check_avito_loop():
    add_log("🔄 Фоновый процесс запущен")

    while True:
        try:
            add_log("🔍 Начинаю проверку Авито...")

            cursor.execute("SELECT id, chat_id, keyword, city, min_price, max_price FROM queries WHERE is_active = 1")
            queries = cursor.fetchall()
            add_log(f"📊 Активных запросов: {len(queries)}")

            for q in queries:
                q_id, chat_id, keyword, city, min_price, max_price = q
                add_log(f"🔍 Проверяю: {keyword} в {city or 'России'}")

                ads = parse_avito(keyword, city, min_price, max_price)
                add_log(f"📦 Найдено объявлений: {len(ads)}")

                for ad in ads:
                    cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad['id'],))
                    if cursor.fetchone():
                        continue

                    text = f"🔔 НОВОЕ ОБЪЯВЛЕНИЕ!\n\n📌 {ad['title']}\n💰 {ad['price']}\n🔗 {ad['link']}"

                    try:
                        if ad['photo']:
                            await bot.send_photo(chat_id, ad['photo'], caption=text)
                        else:
                            await bot.send_message(chat_id, text)
                        add_log(f"✅ Отправлено пользователю {chat_id}: {ad['title'][:30]}")
                    except Exception as e:
                        add_log(f"❌ Ошибка отправки: {e}")

                    cursor.execute("INSERT INTO seen_ads (ad_id, query_id, seen_at) VALUES (?, ?, ?)",
                                   (ad['id'], q_id, datetime.now().isoformat()))
                    conn.commit()

            wait_time = random.randint(180, 420)
            add_log(f"⏳ Следующая проверка через {wait_time // 60} минут")

        except Exception as e:
            add_log(f"❌ Ошибка в фоновом процессе: {e}")

        await asyncio.sleep(random.randint(180, 420))

# ========== ЗАПУСК ==========
async def main():
    add_log("🚀 Бот запущен!")
    asyncio.create_task(check_avito_loop())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
