import asyncio
import random
import sqlite3
import requests
import time
import hashlib
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm import State, StatesGroup
from aiogram.fsm.context import FSMContext
from bs4 import BeautifulSoup
from fake_useragent import UserAgent
import logging
import re

# ========== НАСТРОЙКИ ==========
TOKEN = "8765592284:AAFBd9UL8ld_KxxpFdj20aZvu4u2CLO2Ogk"
ADMIN_ID = 8746212340  # ЗАМЕНИ НА СВОЙ ID

bot = Bot(token=TOKEN)
dp = Dispatcher()
logging.basicConfig(level=logging.INFO)

# ========== ЗАЩИТА ОТ БЛОКИРОВОК ==========
class AvitoProtector:
    def __init__(self):
        self.ua = UserAgent()
        self.min_interval = 3
        self.max_interval = 8
        
    def get_headers(self):
        return {
            "User-Agent": self.ua.random,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate, br",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Cache-Control": "max-age=0",
        }
    
    def wait_before_request(self):
        time.sleep(random.uniform(self.min_interval, self.max_interval))
    
    def get_session(self):
        session = requests.Session()
        session.headers.update(self.get_headers())
        return session

protector = AvitoProtector()

# ========== БАЗА ДАННЫХ ==========
class Database:
    def __init__(self):
        self.conn = sqlite3.connect("avito_bot.db", check_same_thread=False)
        self.cursor = self.conn.cursor()
        self.init_tables()
    
    def init_tables(self):
        self.cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER UNIQUE,
            username TEXT,
            full_name TEXT,
            registered_at TEXT,
            subscription_until TEXT
        )
        """)
        
        self.cursor.execute("""
        CREATE TABLE IF NOT EXISTS queries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            keyword TEXT,
            city TEXT,
            min_price INTEGER,
            max_price INTEGER,
            must_words TEXT,
            is_active INTEGER DEFAULT 1,
            created_at TEXT,
            last_check TEXT,
            check_count INTEGER DEFAULT 0,
            found_count INTEGER DEFAULT 0,
            FOREIGN KEY(chat_id) REFERENCES users(chat_id)
        )
        """)
        
        self.cursor.execute("""
        CREATE TABLE IF NOT EXISTS seen_ads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ad_id TEXT UNIQUE,
            query_id INTEGER,
            seen_at TEXT,
            price INTEGER,
            title TEXT,
            description TEXT,
            FOREIGN KEY(query_id) REFERENCES queries(id)
        )
        """)
        
        self.conn.commit()
    
    def add_user(self, chat_id, username, full_name):
        self.cursor.execute(
            "INSERT OR IGNORE INTO users (chat_id, username, full_name, registered_at) VALUES (?, ?, ?, ?)",
            (chat_id, username, full_name, datetime.now().isoformat())
        )
        self.conn.commit()
    
    def get_user_queries(self, chat_id):
        self.cursor.execute(
            "SELECT id, keyword, city, min_price, max_price, must_words, is_active, created_at, last_check, check_count, found_count FROM queries WHERE chat_id = ? ORDER BY created_at DESC",
            (chat_id,)
        )
        return self.cursor.fetchall()
    
    def add_query(self, chat_id, keyword, city, min_price, max_price, must_words):
        self.cursor.execute("""
            INSERT INTO queries (chat_id, keyword, city, min_price, max_price, must_words, created_at, last_check)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (chat_id, keyword, city, min_price, max_price, must_words, datetime.now().isoformat(), datetime.now().isoformat()))
        self.conn.commit()
        return self.cursor.lastrowid
    
    def deactivate_query(self, query_id):
        self.cursor.execute("UPDATE queries SET is_active = 0 WHERE id = ?", (query_id,))
        self.conn.commit()
    
    def add_seen_ad(self, ad_id, query_id, price, title, description=""):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO seen_ads (ad_id, query_id, seen_at, price, title, description) VALUES (?, ?, ?, ?, ?, ?)",
                (ad_id, query_id, datetime.now().isoformat(), price, title, description)
            )
            self.conn.commit()
            return True
        except:
            return False
    
    def is_ad_seen(self, ad_id):
        self.cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad_id,))
        return self.cursor.fetchone() is not None
    
    def update_query_stats(self, query_id, found_count=0):
        self.cursor.execute(
            "UPDATE queries SET last_check = ?, check_count = check_count + 1, found_count = found_count + ? WHERE id = ?",
            (datetime.now().isoformat(), found_count, query_id)
        )
        self.conn.commit()
    
    def get_user_subscription(self, chat_id):
        self.cursor.execute("SELECT subscription_until FROM users WHERE chat_id = ?", (chat_id,))
        result = self.cursor.fetchone()
        if result and result[0]:
            return datetime.fromisoformat(result[0])
        return None
    
    def set_subscription(self, chat_id, days):
        new_date = datetime.now() + timedelta(days=days)
        self.cursor.execute("UPDATE users SET subscription_until = ? WHERE chat_id = ?", (new_date.isoformat(), chat_id))
        self.conn.commit()
        return new_date
    
    def get_stats(self):
        self.cursor.execute("SELECT COUNT(*) FROM users")
        users = self.cursor.fetchone()[0]
        self.cursor.execute("SELECT COUNT(*) FROM queries WHERE is_active = 1")
        active_queries = self.cursor.fetchone()[0]
        self.cursor.execute("SELECT COUNT(*) FROM seen_ads")
        total_ads = self.cursor.fetchone()[0]
        return {"users": users, "active_queries": active_queries, "total_ads": total_ads}

db = Database()

# ========== КЛАВИАТУРЫ ==========
def main_menu():
    buttons = [
        [InlineKeyboardButton(text="➕ Добавить поиск", callback_data="add_query")],
        [InlineKeyboardButton(text="📋 Мои поиски", callback_data="my_queries")],
        [InlineKeyboardButton(text="⏹ Остановить поиск", callback_data="stop_query")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="❓ Помощь", callback_data="help")],
    ]
    if ADMIN_ID == 8746212340:
        buttons.append([InlineKeyboardButton(text="📋 Логи", callback_data="show_logs")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ========== ПАРСИНГ ==========
def parse_avito(keyword, city=None, min_price=None, max_price=None):
    base_url = "https://www.avito.ru"
    if city and city not in ["Россия", "россия"]:
        url = f"{base_url}/{city}?q={keyword}"
    else:
        url = f"{base_url}/rossiya?q={keyword}"
    
    if min_price and min_price > 0:
        url += f"&p={min_price}"
    if max_price and max_price > 0:
        url += f"&pmax={max_price}"
    
    protector.wait_before_request()
    
    try:
        session = protector.get_session()
        response = session.get(url, timeout=20)
        
        if "captcha" in response.text.lower() or "проверка" in response.text.lower():
            logging.warning("Обнаружена капча! Пауза 10 минут...")
            time.sleep(600)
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
                price_text = price_tag.get_text(strip=True)
                price_digits = ''.join(filter(str.isdigit, price_text))
                price = int(price_digits) if price_digits else 0
                
                result.append({
                    "id": ad_id or hashlib.md5(link_tag.get("href", "").encode()).hexdigest(),
                    "title": title_tag.get_text(strip=True),
                    "price": price,
                    "price_text": price_text,
                    "link": "https://avito.ru" + link_tag.get("href", ""),
                    "photo": photo_tag.get("src") if photo_tag else None,
                })
        
        return result
        
    except Exception as e:
        logging.error(f"Ошибка парсинга: {e}")
        return []

def parse_ad_description(url):
    protector.wait_before_request()
    try:
        session = protector.get_session()
        response = session.get(url, timeout=20)
        soup = BeautifulSoup(response.text, "html.parser")
        desc_tag = soup.find("div", class_="item-description")
        if not desc_tag:
            desc_tag = soup.find("div", {"data-marker": "item-view/item-description"})
        if desc_tag:
            return desc_tag.get_text(strip=True)
        return ""
    except:
        return ""

def check_filters(description, must_words):
    if not must_words:
        return True
    description_lower = description.lower()
    words = [w.strip().lower() for w in must_words.split(',') if w.strip()]
    return all(word in description_lower for word in words)

# ========== FSM ==========
class AddQueryStates(StatesGroup):
    keyword = State()
    city = State()
    min_price = State()
    max_price = State()
    must_words = State()

@dp.message(Command("start"))
async def start(message: types.Message):
    db.add_user(
        message.chat.id,
        message.from_user.username or "Unknown",
        message.from_user.full_name or "Unknown"
    )
    
    sub = db.get_user_subscription(message.chat.id)
    sub_text = f"до {sub.strftime('%d.%m.%Y')}" if sub and sub > datetime.now() else "❌ не активна"
    
    await message.answer(
        f"🚀 **AvitoHunterBot**\n\n"
        f"📌 Подписка: {sub_text}\n\n"
        f"➕ Добавь поиск и получай новые объявления с фильтрацией.",
        reply_markup=main_menu()
    )

@dp.message(Command("activate"))
async def activate_user(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Доступ запрещён")
        return
    
    parts = message.text.split()
    if len(parts) != 3:
        await message.answer("❌ Использование: /activate [chat_id] [дней]")
        return
    
    try:
        chat_id = int(parts[1])
        days = int(parts[2])
        new_date = db.set_subscription(chat_id, days)
        await message.answer(f"✅ Подписка активирована до {new_date.strftime('%d.%m.%Y')}")
        await bot.send_message(chat_id, f"✅ Ваша подписка активирована до {new_date.strftime('%d.%m.%Y')}")
    except:
        await message.answer("❌ Ошибка. Проверь ID и количество дней.")

@dp.message(Command("status"))
async def status(message: types.Message):
    sub = db.get_user_subscription(message.chat.id)
    if sub and sub > datetime.now():
        await message.answer(f"✅ Подписка активна до {sub.strftime('%d.%m.%Y')}")
    else:
        await message.answer("❌ Подписка не активна")

@dp.callback_query(F.data == "add_query")
async def add_query_start(callback: types.CallbackQuery, state: FSMContext):
    # Проверка подписки
    sub = db.get_user_subscription(callback.from_user.id)
    if not sub or sub < datetime.now():
        await callback.message.edit_text(
            "❌ Подписка не активна.\n\n"
            "Для использования бота необходимо оформить подписку.\n"
            "Свяжитесь с админом для оплаты."
        )
        await callback.answer()
        return
    
    await state.clear()
    await state.set_state(AddQueryStates.keyword)
    await callback.message.edit_text("🔍 **Что ищем?** (например: iPhone 14, квартира, Toyota)")
    await callback.answer()

@dp.message(AddQueryStates.keyword)
async def process_keyword(message: types.Message, state: FSMContext):
    if len(message.text.strip()) < 2:
        await message.answer("❌ Слишком коротко. Введите минимум 2 символа.")
        return
    await state.update_data(keyword=message.text.strip())
    await state.set_state(AddQueryStates.city)
    await message.answer("📍 **Город** (или 'пропустить' для поиска по всей России):")

@dp.message(AddQueryStates.city)
async def process_city(message: types.Message, state: FSMContext):
    city = None if message.text.lower() == "пропустить" else message.text.strip()
    await state.update_data(city=city)
    await state.set_state(AddQueryStates.min_price)
    await message.answer("💰 **Минимальная цена** (или 0 для пропуска):")

@dp.message(AddQueryStates.min_price)
async def process_min_price(message: types.Message, state: FSMContext):
    try:
        min_price = int(message.text.strip())
        await state.update_data(min_price=min_price if min_price > 0 else None)
        await state.set_state(AddQueryStates.max_price)
        await message.answer("💰 **Максимальная цена** (или 0 для пропуска):")
    except ValueError:
        await message.answer("❌ Введите число!")

@dp.message(AddQueryStates.max_price)
async def process_max_price(message: types.Message, state: FSMContext):
    try:
        max_price = int(message.text.strip())
        await state.update_data(max_price=max_price if max_price > 0 else None)
        await state.set_state(AddQueryStates.must_words)
        await message.answer(
            "🔍 **Слова, которые ОБЯЗАТЕЛЬНО должны быть в описании**\n\n"
            "Напиши их через запятую (например: батарея, оригинал, 2024)\n"
            "Или отправь 'пропустить' если не нужно."
        )
    except ValueError:
        await message.answer("❌ Введите число!")

@dp.message(AddQueryStates.must_words)
async def process_must_words(message: types.Message, state: FSMContext):
    must_words = None if message.text.lower() == "пропустить" else message.text.strip()
    data = await state.get_data()
    
    db.add_query(
        message.chat.id,
        data['keyword'],
        data['city'],
        data['min_price'],
        data['max_price'],
        must_words
    )
    
    await state.clear()
    
    filter_text = f"🔍 Фильтр: {must_words}" if must_words else "🔍 Фильтр не установлен"
    
    await message.answer(
        f"✅ **Поиск добавлен!**\n\n"
        f"🔍 **Что ищем:** {data['keyword']}\n"
        f"📍 **Город:** {data['city'] or 'Россия'}\n"
        f"💰 **Цена:** от {data['min_price'] or '0'} до {data['max_price'] or '∞'}\n"
        f"{filter_text}",
        reply_markup=main_menu()
    )

@dp.callback_query(F.data == "my_queries")
async def show_queries(callback: types.CallbackQuery):
    queries = db.get_user_queries(callback.from_user.id)
    if not queries:
        await callback.message.edit_text("📭 Нет активных поисков.", reply_markup=main_menu())
        await callback.answer()
        return
    
    text = "📋 **Ваши поиски:**\n\n"
    for q in queries:
        status = "✅" if q[5] == 1 else "⏹"
        filter_text = f"🔍 {q[6]}" if q[6] else "🔍 Без фильтра"
        text += f"{status} **ID {q[0]}** | {q[1]}\n"
        text += f"   📍 {q[2] or 'Россия'} | 💰 {q[3] or '0'} - {q[4] or '∞'}\n"
        text += f"   {filter_text}\n"
        text += f"   Проверок: {q[8]} | Найдено: {q[9]}\n\n"
    
    await callback.message.edit_text(text, reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "stop_query")
async def stop_query_start(callback: types.CallbackQuery):
    queries = db.get_user_queries(callback.from_user.id)
    active = [q for q in queries if q[5] == 1]
    if not active:
        await callback.message.edit_text("📭 Нет активных поисков.", reply_markup=main_menu())
        await callback.answer()
        return
    
    buttons = [[InlineKeyboardButton(text=f"⏹ {q[1]} (ID: {q[0]})", callback_data=f"stop_{q[0]}")] for q in active]
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_menu")])
    
    await callback.message.edit_text(
        "Выберите поиск для остановки:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("stop_"))
async def stop_query(callback: types.CallbackQuery):
    q_id = int(callback.data.split("_")[1])
    db.deactivate_query(q_id)
    await callback.message.edit_text("✅ Поиск остановлен.", reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "stats")
async def show_stats(callback: types.CallbackQuery):
    stats = db.get_stats()
    await callback.message.edit_text(
        f"📊 **Статистика бота**\n\n"
        f"👥 Пользователей: {stats['users']}\n"
        f"🔍 Активных поисков: {stats['active_queries']}\n"
        f"📦 Всего объявлений: {stats['total_ads']}",
        reply_markup=main_menu()
    )
    await callback.answer()

@dp.callback_query(F.data == "help")
async def show_help(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "❓ **Помощь**\n\n"
        "1️⃣ Нажми '➕ Добавить поиск'\n"
        "2️⃣ Введи **что ищем**\n"
        "3️⃣ Введи **город** или 'пропустить'\n"
        "4️⃣ Введи **цены** или 0\n"
        "5️⃣ Введи **нужные слова** через запятую\n\n"
        "Команды:\n"
        "/start — Главное меню\n"
        "/status — Статус подписки",
        reply_markup=main_menu()
    )
    await callback.answer()

@dp.callback_query(F.data == "show_logs")
async def show_logs(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    try:
        with open("avito_bot.log", "r") as f:
            lines = f.readlines()
            text = "📋 **Последние 10 логов:**\n\n" + "".join(lines[-10:])
            await callback.message.edit_text(text, reply_markup=main_menu())
    except:
        await callback.message.edit_text("📭 Логов пока нет", reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "back_menu")
async def back_to_menu(callback: types.CallbackQuery):
    await callback.message.edit_text("Главное меню:", reply_markup=main_menu())
    await callback.answer()

# ========== ФОНОВЫЙ ПРОЦЕСС ==========
async def check_avito_loop():
    logging.info("🔄 Фоновый процесс запущен")
    
    while True:
        try:
            db.cursor.execute(
                "SELECT id, chat_id, keyword, city, min_price, max_price, must_words FROM queries WHERE is_active = 1"
            )
            queries = db.cursor.fetchall()
            
            for q in queries:
                q_id, chat_id, keyword, city, min_price, max_price, must_words = q
                
                # Проверка подписки
                sub = db.get_user_subscription(chat_id)
                if not sub or sub < datetime.now():
                    db.deactivate_query(q_id)
                    continue
                
                ads = parse_avito(keyword, city, min_price, max_price)
                found_count = 0
                
                for ad in ads:
                    if db.is_ad_seen(ad['id']):
                        continue
                    
                    if must_words:
                        description = parse_ad_description(ad['link'])
                        if not check_filters(description, must_words):
                            continue
                    else:
                        description = ""
                    
                    text = f"🔔 **НОВОЕ ОБЪЯВЛЕНИЕ!**\n\n"
                    text += f"📌 **{ad['title']}**\n"
                    text += f"💰 {ad['price_text']}\n"
                    text += f"🔗 [Ссылка]({ad['link']})"
                    
                    try:
                        if ad['photo']:
                            await bot.send_photo(chat_id, ad['photo'], caption=text)
                        else:
                            await bot.send_message(chat_id, text)
                        found_count += 1
                    except Exception as e:
                        logging.error(f"Ошибка отправки: {e}")
                    
                    db.add_seen_ad(ad['id'], q_id, ad['price'], ad['title'], description)
                
                db.update_query_stats(q_id, found_count)
            
            wait_time = random.randint(180, 420)
            logging.info(f"⏳ Следующая проверка через {wait_time//60} минут")
            await asyncio.sleep(wait_time)
                
        except Exception as e:
            logging.error(f"Ошибка в фоновом процессе: {e}")
            await asyncio.sleep(300)

# ========== ЗАПУСК ==========
async def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[logging.FileHandler("avito_bot.log"), logging.StreamHandler()]
    )
    
    logging.info("🚀 Бот запущен!")
    asyncio.create_task(check_avito_loop())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
