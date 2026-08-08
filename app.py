import asyncio
import random
import sqlite3
import requests
import time
import hashlib
import logging
import os
import sys
import pickle
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from bs4 import BeautifulSoup
from fake_useragent import UserAgent
from logging.handlers import RotatingFileHandler
import json
import psutil

# ============================================================
# 1. ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ
# ============================================================
TOKEN = os.getenv("TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHECK_INTERVAL_MIN = int(os.getenv("CHECK_INTERVAL_MIN", "180"))
CHECK_INTERVAL_MAX = int(os.getenv("CHECK_INTERVAL_MAX", "420"))
MAX_QUERIES_PER_USER = int(os.getenv("MAX_QUERIES_PER_USER", "10"))
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "10"))

if not TOKEN:
    raise ValueError("❌ TOKEN не задан!")
if not ADMIN_ID:
    raise ValueError("❌ ADMIN_ID не задан!")

# ============================================================
# 2. ЛОГИРОВАНИЕ
# ============================================================
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

file_handler = RotatingFileHandler(
    "avito_bot.log",
    maxBytes=10_000_000,
    backupCount=3
)
file_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(file_handler)

logger.info("🚀 Бот запускается...")

# ============================================================
# 3. БОТ
# ============================================================
bot = Bot(token=TOKEN)
dp = Dispatcher()

# ============================================================
# 4. ПАРСИНГ
# ============================================================
class AvitoParser:
    def __init__(self):
        self.ua = UserAgent()
        self.session = None
        self.cookies_file = "cookies.pkl"
        self.cache = {}
        self.cache_ttl = 900
        self.last_request_time = 0
        self.min_request_interval = 5
        self.load_cookies()
        self.total_requests = 0
        self.total_errors = 0
    
    def load_cookies(self):
        try:
            with open(self.cookies_file, "rb") as f:
                self.session = requests.Session()
                self.session.cookies.update(pickle.load(f))
                logger.info("✅ Куки загружены")
        except:
            self.session = requests.Session()
            logger.info("🆕 Новая сессия без куки")
    
    def save_cookies(self):
        try:
            with open(self.cookies_file, "wb") as f:
                pickle.dump(self.session.cookies, f)
        except Exception as e:
            logger.error(f"❌ Ошибка сохранения куки: {e}")
    
    def get_cache_key(self, keyword, city, region, min_price, max_price):
        return f"{keyword}|{city}|{region}|{min_price}|{max_price}"
    
    def get_from_cache(self, key):
        if key in self.cache:
            data, timestamp = self.cache[key]
            if (datetime.now() - timestamp).seconds < self.cache_ttl:
                return data
        return None
    
    def set_cache(self, key, data):
        self.cache[key] = (data, datetime.now())
    
    def wait_for_request(self):
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        if time_since_last < self.min_request_interval:
            wait_time = self.min_request_interval - time_since_last + random.uniform(0, 2)
            time.sleep(wait_time)
        self.last_request_time = time.time()
        self.total_requests += 1
    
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
    
    def build_url(self, keyword, city=None, region=None, min_price=None, max_price=None):
        base_url = "https://www.avito.ru"
        if city and city not in ["Россия", "россия"]:
            url = f"{base_url}/{city}?q={keyword}"
        elif region and region not in ["Россия", "россия"]:
            url = f"{base_url}/{region}?q={keyword}"
        else:
            url = f"{base_url}/rossiya?q={keyword}"
        if min_price and min_price > 0:
            url += f"&p={min_price}"
        if max_price and max_price > 0:
            url += f"&pmax={max_price}"
        return url
    
    def parse_avito(self, keyword, city=None, region=None, min_price=None, max_price=None):
        try:
            cache_key = self.get_cache_key(keyword, city, region, min_price, max_price)
            cached_data = self.get_from_cache(cache_key)
            if cached_data is not None:
                logger.info(f"✅ Кеш: {keyword}")
                return cached_data
            
            self.wait_for_request()
            url = self.build_url(keyword, city, region, min_price, max_price)
            
            response = self.session.get(url, headers=self.get_headers(), timeout=20)
            self.save_cookies()
            
            if "captcha" in response.text.lower() or "проверка" in response.text.lower():
                logger.warning(f"⚠️ Капча для {keyword}")
                self.total_errors += 1
                return []
            
            result = self._extract_items(response.text)
            self.set_cache(cache_key, result)
            return result
            
        except Exception as e:
            logger.error(f"❌ Ошибка парсинга {keyword}: {e}")
            self.total_errors += 1
            return []
    
    def _extract_items(self, html):
        """Извлекает объявления из HTML с актуальными классами Avito (август 2026)"""
        try:
            soup = BeautifulSoup(html, "html.parser")
            items = soup.find_all("div", class_="iva-item-body")
            result = []
            
            for item in items[:5]:
                try:
                    title_tag = item.find("a", class_="title-root")
                    price_tag = item.find("span", class_="price-root")
                    link_tag = item.find("a", class_="link-root")
                    photo_tag = item.find("img", class_="photo-image")
                    ad_id = item.get("data-item-id")
                    
                    if title_tag and price_tag and link_tag:
                        price_text = price_tag.get_text(strip=True)
                        price_digits = ''.join(filter(str.isdigit, price_text))
                        price = int(price_digits) if price_digits else 0
                        
                        result.append({
                            "id": ad_id or hashlib.md5(link_tag.get("href", "").encode()).hexdigest(),
                            "title": title_tag.get_text(strip=True)[:200],
                            "price": price,
                            "price_text": price_text,
                            "link": "https://avito.ru" + link_tag.get("href", ""),
                            "photo": photo_tag.get("src") if photo_tag else None,
                        })
                except Exception as e:
                    logger.error(f"❌ Ошибка извлечения: {e}")
                    continue
            
            return result
        except Exception as e:
            logger.error(f"❌ Ошибка парсинга HTML: {e}")
            return []
    
    def parse_ad_description(self, url):
        try:
            response = self.session.get(url, headers=self.get_headers(), timeout=15)
            soup = BeautifulSoup(response.text, "html.parser")
            desc_tag = soup.find("div", class_="item-description")
            if not desc_tag:
                desc_tag = soup.find("div", {"data-marker": "item-view/item-description"})
            if desc_tag:
                return desc_tag.get_text(strip=True)[:1000]
            return ""
        except:
            return ""

parser = AvitoParser()

# ============================================================
# 5. БАЗА ДАННЫХ
# ============================================================
class Database:
    def __init__(self):
        self.conn = None
        self.cursor = None
        self.connect()
        self.init_tables()
        self.enable_wal()
    
    def connect(self):
        try:
            self.conn = sqlite3.connect("avito_bot.db", check_same_thread=False)
            self.cursor = self.conn.cursor()
        except Exception as e:
            logger.error(f"❌ Ошибка БД: {e}")
            time.sleep(5)
            self.connect()
    
    def enable_wal(self):
        try:
            self.cursor.execute("PRAGMA journal_mode=WAL")
            self.conn.commit()
        except:
            pass
    
    def init_tables(self):
        try:
            self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER UNIQUE,
                username TEXT,
                full_name TEXT,
                registered_at TEXT,
                subscription_until TEXT,
                is_admin INTEGER DEFAULT 0
            )
            """)
            self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS queries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                keyword TEXT,
                city TEXT,
                region TEXT,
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
        except Exception as e:
            logger.error(f"❌ Ошибка создания таблиц: {e}")
    
    def add_user(self, chat_id, username, full_name):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO users (chat_id, username, full_name, registered_at) VALUES (?, ?, ?, ?)",
                (chat_id, username or "Unknown", full_name or "Unknown", datetime.now().isoformat())
            )
            self.conn.commit()
        except:
            pass
    
    def get_user(self, chat_id):
        try:
            self.cursor.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,))
            return self.cursor.fetchone()
        except:
            return None
    
    def get_user_by_username(self, username):
        try:
            self.cursor.execute("SELECT chat_id FROM users WHERE username = ?", (username,))
            return self.cursor.fetchone()
        except:
            return None
    
    def get_user_subscription(self, chat_id):
        try:
            self.cursor.execute("SELECT subscription_until FROM users WHERE chat_id = ?", (chat_id,))
            result = self.cursor.fetchone()
            if result and result[0]:
                return datetime.fromisoformat(result[0])
            return None
        except:
            return None
    
    def set_subscription(self, chat_id, days):
        try:
            new_date = datetime.now() + timedelta(days=days)
            self.cursor.execute("UPDATE users SET subscription_until = ? WHERE chat_id = ?", (new_date.isoformat(), chat_id))
            self.conn.commit()
            return new_date
        except:
            return None
    
    def get_user_queries(self, chat_id):
        try:
            self.cursor.execute(
                "SELECT id, keyword, city, region, min_price, max_price, must_words, is_active, created_at, last_check, check_count, found_count FROM queries WHERE chat_id = ? ORDER BY created_at DESC",
                (chat_id,)
            )
            return self.cursor.fetchall()
        except:
            return []
    
    def get_all_active_queries(self):
        try:
            self.cursor.execute(
                "SELECT id, chat_id, keyword, city, region, min_price, max_price, must_words FROM queries WHERE is_active = 1"
            )
            return self.cursor.fetchall()
        except:
            return []
    
    def get_active_query_count(self, chat_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
            return self.cursor.fetchone()[0]
        except:
            return 0
    
    def add_query(self, chat_id, keyword, city, region, min_price, max_price, must_words):
        try:
            self.cursor.execute("""
                INSERT INTO queries (chat_id, keyword, city, region, min_price, max_price, must_words, created_at, last_check)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (chat_id, keyword, city, region, min_price, max_price, must_words, datetime.now().isoformat(), datetime.now().isoformat()))
            self.conn.commit()
            return self.cursor.lastrowid
        except:
            return None
    
    def deactivate_query(self, query_id):
        try:
            self.cursor.execute("UPDATE queries SET is_active = 0 WHERE id = ?", (query_id,))
            self.conn.commit()
            return True
        except:
            return False
    
    def update_query_stats(self, query_id, found_count=0):
        try:
            self.cursor.execute(
                "UPDATE queries SET last_check = ?, check_count = check_count + 1, found_count = found_count + ? WHERE id = ?",
                (datetime.now().isoformat(), found_count, query_id)
            )
            self.conn.commit()
        except:
            pass
    
    def add_seen_ad_batch(self, ad_list):
        if not ad_list:
            return True
        try:
            for ad in ad_list:
                self.cursor.execute(
                    "INSERT OR IGNORE INTO seen_ads (ad_id, query_id, seen_at, price, title, description) VALUES (?, ?, ?, ?, ?, ?)",
                    (ad['ad_id'], ad['query_id'], datetime.now().isoformat(), ad['price'], ad['title'], ad.get('description', '')[:500])
                )
            self.conn.commit()
            return True
        except:
            return False
    
    def is_ad_seen(self, ad_id):
        try:
            self.cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad_id,))
            return self.cursor.fetchone() is not None
        except:
            return True
    
    def delete_old_seen_ads(self, days=30):
        try:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat()
            self.cursor.execute("DELETE FROM seen_ads WHERE seen_at < ?", (cutoff,))
            self.conn.commit()
        except:
            pass
    
    def get_db_size(self):
        try:
            self.cursor.execute("SELECT page_count * page_size FROM pragma_page_count, pragma_page_size")
            return self.cursor.fetchone()[0] / (1024 * 1024)
        except:
            return 0

db = Database()

# ============================================================
# 6. КЛАВИАТУРЫ (РАЗДЕЛЕНИЕ: АДМИН / ПОЛЬЗОВАТЕЛИ)
# ============================================================
def main_menu(chat_id=None):
    """Главное меню. Если chat_id = ADMIN_ID — показывает админские кнопки"""
    buttons = [
        [InlineKeyboardButton(text="➕ Добавить поиск", callback_data="add_query")],
        [InlineKeyboardButton(text="📋 Мои поиски", callback_data="my_queries")],
        [InlineKeyboardButton(text="⏹ Остановить поиск", callback_data="stop_query")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="❓ Помощь", callback_data="help")],
    ]
    
    # Кнопка "Здоровье бота" — только для админа
    if chat_id == ADMIN_ID:
        buttons.append([InlineKeyboardButton(text="🏥 Здоровье бота", callback_data="health")])
        buttons.append([InlineKeyboardButton(text="➕ Добавить подписчика", callback_data="add_subscriber")])
        buttons.append([InlineKeyboardButton(text="📋 Логи", callback_data="show_logs")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ============================================================
# 7. FSM
# ============================================================
class AddSubscriberStates(StatesGroup):
    user_id = State()
    days = State()

class AddQueryStates(StatesGroup):
    keyword = State()
    city = State()
    region = State()
    min_price = State()
    max_price = State()
    must_words = State()

# ============================================================
# 8. ОБРАБОТЧИКИ КОМАНД
# ============================================================
@dp.message(Command("start"))
async def start(message: types.Message):
    try:
        db.add_user(
            message.chat.id,
            message.from_user.username,
            message.from_user.full_name
        )
        sub = db.get_user_subscription(message.chat.id)
        sub_text = f"✅ до {sub.strftime('%d.%m.%Y')}" if sub and sub > datetime.now() else "❌ не активна"
        await message.answer(
            f"🚀 **AvitoHunterBot**\n\n"
            f"📌 Подписка: {sub_text}\n\n"
            f"➕ Добавь поиск и получай новые объявления с фильтрацией.\n\n"
            f"📋 Команды: /start — меню, /status — подписка",
            reply_markup=main_menu(message.chat.id)
        )
    except Exception as e:
        logger.error(f"❌ start: {e}")

@dp.message(Command("activate"))
async def activate_user(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Доступ запрещён")
        return
    parts = message.text.split()
    if len(parts) != 3:
        await message.answer("❌ /activate [chat_id] [дней]")
        return
    try:
        chat_id = int(parts[1])
        days = int(parts[2])
        new_date = db.set_subscription(chat_id, days)
        if new_date:
            await message.answer(f"✅ Активировано до {new_date.strftime('%d.%m.%Y')}")
            await bot.send_message(chat_id, f"✅ Ваша подписка активирована до {new_date.strftime('%d.%m.%Y')}")
    except Exception as e:
        logger.error(f"❌ activate: {e}")
        await message.answer("❌ Ошибка")

@dp.message(Command("status"))
async def status(message: types.Message):
    try:
        sub = db.get_user_subscription(message.chat.id)
        if sub and sub > datetime.now():
            await message.answer(f"✅ Активна до {sub.strftime('%d.%m.%Y')}")
        else:
            await message.answer("❌ Не активна")
    except Exception as e:
        logger.error(f"❌ status: {e}")

# ============================================================
# 9. ДОБАВЛЕНИЕ ПОДПИСЧИКА (ТОЛЬКО АДМИН)
# ============================================================
@dp.callback_query(F.data == "add_subscriber")
async def add_subscriber_start(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    await state.clear()
    await state.set_state(AddSubscriberStates.user_id)
    await callback.message.edit_text(
        "👤 **Добавление подписчика**\n\n"
        "Введите Telegram ID пользователя (число) или его @username.\n\n"
        "Пример: `123456789` или `@ivanov`",
        reply_markup=main_menu(callback.from_user.id)
    )
    await callback.answer()

@dp.message(AddSubscriberStates.user_id)
async def process_subscriber_id(message: types.Message, state: FSMContext):
    try:
        user_input = message.text.strip()
        if user_input.startswith("@"):
            username = user_input[1:]
            user_data = db.get_user_by_username(username)
            if not user_data:
                await message.answer("❌ Пользователь с таким username не найден.")
                return
            chat_id = user_data[0]
        else:
            try:
                chat_id = int(user_input)
            except:
                await message.answer("❌ Введите число или @username")
                return
        
        user = db.get_user(chat_id)
        if not user:
            await message.answer(f"❌ Пользователь с ID {chat_id} не найден.")
            return
        
        await state.update_data(chat_id=chat_id)
        await state.set_state(AddSubscriberStates.days)
        await message.answer(f"👤 Найден: {user[2] or user[3] or 'Unknown'}\n\n📅 Введите количество дней")
        
    except Exception as e:
        logger.error(f"❌ add_subscriber_id: {e}")
        await message.answer("❌ Ошибка")

@dp.message(AddSubscriberStates.days)
async def process_subscriber_days(message: types.Message, state: FSMContext):
    try:
        days = int(message.text.strip())
        if days <= 0:
            await message.answer("❌ Введите положительное число")
            return
        
        data = await state.get_data()
        chat_id = data['chat_id']
        new_date = db.set_subscription(chat_id, days)
        
        if new_date:
            await state.clear()
            await message.answer(
                f"✅ **Подписка активирована!**\n\n"
                f"👤 Пользователь: {chat_id}\n"
                f"📅 Дней: {days}\n"
                f"📆 Активна до: {new_date.strftime('%d.%m.%Y')}",
                reply_markup=main_menu(message.from_user.id)
            )
            try:
                await bot.send_message(
                    chat_id,
                    f"✅ Ваша подписка активирована до {new_date.strftime('%d.%m.%Y')}"
                )
            except:
                pass
        else:
            await message.answer("❌ Ошибка активации")
            
    except ValueError:
        await message.answer("❌ Введите число!")

# ============================================================
# 10. ЗДОРОВЬЕ БОТА (ТОЛЬКО АДМИН)
# ============================================================
@dp.callback_query(F.data == "health")
async def health_button(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    try:
        total_queries = len(db.get_all_active_queries())
        db_size = db.get_db_size()
        cache_size = len(parser.cache)
        mem = psutil.virtual_memory()
        
        text = f"🏥 **Здоровье бота**\n\n"
        text += f"🔍 Активных поисков: {total_queries}\n"
        text += f"💾 Размер БД: {db_size:.2f} МБ\n"
        text += f"🗄 Кеш запросов: {cache_size}\n"
        text += f"📨 Всего запросов: {parser.total_requests}\n"
        text += f"❌ Ошибок: {parser.total_errors}\n"
        text += f"🧠 Память: {mem.used//(1024**2)}/{mem.total//(1024**2)} МБ ({mem.percent}%)"
        
        try:
            await callback.message.edit_text(text, reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer(text, reply_markup=main_menu(callback.from_user.id))
            
    except Exception as e:
        logger.error(f"❌ health: {e}")
        await callback.answer("❌ Ошибка", show_alert=True)
    await callback.answer()

# ============================================================
# 11. ДОБАВЛЕНИЕ ПОИСКА
# ============================================================
@dp.callback_query(F.data == "add_query")
async def add_query_start(callback: types.CallbackQuery, state: FSMContext):
    try:
        sub = db.get_user_subscription(callback.from_user.id)
        if not sub or sub < datetime.now():
            await callback.answer("❌ Подписка не активна", show_alert=True)
            return
        if db.get_active_query_count(callback.from_user.id) >= MAX_QUERIES_PER_USER:
            await callback.answer(f"❌ Максимум {MAX_QUERIES_PER_USER}", show_alert=True)
            return
        await state.clear()
        await state.set_state(AddQueryStates.keyword)
        try:
            await callback.message.edit_text("🔍 **Что ищем?**")
        except:
            await callback.message.answer("🔍 **Что ищем?**")
        await callback.answer()
    except Exception as e:
        logger.error(f"❌ add_query: {e}")

@dp.message(AddQueryStates.keyword)
async def process_keyword(message: types.Message, state: FSMContext):
    try:
        if len(message.text.strip()) < 2:
            await message.answer("❌ Минимум 2 символа")
            return
        await state.update_data(keyword=message.text.strip())
        await state.set_state(AddQueryStates.city)
        await message.answer("📍 **Город** (или 'пропустить')")
    except Exception as e:
        logger.error(f"❌ keyword: {e}")
        await state.clear()

@dp.message(AddQueryStates.city)
async def process_city(message: types.Message, state: FSMContext):
    try:
        city = None if message.text.lower() == "пропустить" else message.text.strip()
        await state.update_data(city=city)
        await state.set_state(AddQueryStates.region)
        await message.answer("📍 **Область** (или 'пропустить')")
    except Exception as e:
        logger.error(f"❌ city: {e}")
        await state.clear()

@dp.message(AddQueryStates.region)
async def process_region(message: types.Message, state: FSMContext):
    try:
        region = None if message.text.lower() == "пропустить" else message.text.strip()
        await state.update_data(region=region)
        await state.set_state(AddQueryStates.min_price)
        await message.answer("💰 **Мин. цена** (или 0)")
    except Exception as e:
        logger.error(f"❌ region: {e}")
        await state.clear()

@dp.message(AddQueryStates.min_price)
async def process_min_price(message: types.Message, state: FSMContext):
    try:
        min_price = int(message.text.strip())
        await state.update_data(min_price=min_price if min_price > 0 else None)
        await state.set_state(AddQueryStates.max_price)
        await message.answer("💰 **Макс. цена** (или 0)")
    except ValueError:
        await message.answer("❌ Введите число!")
    except Exception as e:
        logger.error(f"❌ min_price: {e}")
        await state.clear()

@dp.message(AddQueryStates.max_price)
async def process_max_price(message: types.Message, state: FSMContext):
    try:
        max_price = int(message.text.strip())
        await state.update_data(max_price=max_price if max_price > 0 else None)
        await state.set_state(AddQueryStates.must_words)
        await message.answer("🔍 **Нужные слова** (через запятую) или 'пропустить'")
    except ValueError:
        await message.answer("❌ Введите число!")
    except Exception as e:
        logger.error(f"❌ max_price: {e}")
        await state.clear()

@dp.message(AddQueryStates.must_words)
async def process_must_words(message: types.Message, state: FSMContext):
    try:
        must_words = None if message.text.lower() == "пропустить" else message.text.strip()
        data = await state.get_data()
        query_id = db.add_query(
            message.chat.id,
            data.get('keyword', ''),
            data.get('city'),
            data.get('region'),
            data.get('min_price'),
            data.get('max_price'),
            must_words
        )
        await state.clear()
        if query_id:
            location = data.get('city') or data.get('region') or 'Россия'
            filter_text = f"🔍 Фильтр: {must_words}" if must_words else "🔍 Без фильтра"
            await message.answer(
                f"✅ **Поиск добавлен!**\n\n"
                f"🔍 {data.get('keyword', '')}\n"
                f"📍 {location}\n"
                f"💰 {data.get('min_price') or '0'} - {data.get('max_price') or '∞'}\n"
                f"{filter_text}",
                reply_markup=main_menu(message.chat.id)
            )
        else:
            await message.answer("❌ Ошибка сохранения", reply_markup=main_menu(message.chat.id))
    except Exception as e:
        logger.error(f"❌ must_words: {e}")
        await state.clear()

# ============================================================
# 12. ОСТАЛЬНЫЕ ОБРАБОТЧИКИ
# ============================================================
@dp.callback_query(F.data == "my_queries")
async def show_queries(callback: types.CallbackQuery):
    try:
        queries = db.get_user_queries(callback.from_user.id)
        if not queries:
            await callback.message.edit_text("📭 Нет поисков", reply_markup=main_menu(callback.from_user.id))
            await callback.answer()
            return
        text = "📋 **Ваши поиски:**\n\n"
        for q in queries:
            status = "✅" if q[7] == 1 else "⏹"
            location = q[2] or q[3] or 'Россия'
            filter_text = f"🔍 {q[6]}" if q[6] else "🔍 Без фильтра"
            text += f"{status} **ID {q[0]}** | {q[1]}\n"
            text += f"   📍 {location} | 💰 {q[4] or '0'} - {q[5] or '∞'}\n"
            text += f"   {filter_text}\n"
            text += f"   Проверок: {q[9]} | Найдено: {q[10]}\n\n"
        await callback.message.edit_text(text, reply_markup=main_menu(callback.from_user.id))
    except Exception as e:
        logger.error(f"❌ my_queries: {e}")
        try:
            await callback.message.edit_text("📭 Нет поисков", reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer("📭 Нет поисков", reply_markup=main_menu(callback.from_user.id))
    await callback.answer()

@dp.callback_query(F.data == "stop_query")
async def stop_query_start(callback: types.CallbackQuery):
    try:
        queries = db.get_user_queries(callback.from_user.id)
        active = [q for q in queries if q[7] == 1]
        if not active:
            await callback.answer("📭 Нет активных", show_alert=True)
            return
        buttons = [[InlineKeyboardButton(text=f"⏹ {q[1]} (ID: {q[0]})", callback_data=f"stop_{q[0]}")] for q in active]
        buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_menu")])
        try:
            await callback.message.edit_text(
                "Выберите поиск:",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
            )
        except:
            await callback.message.answer(
                "Выберите поиск:",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
            )
    except Exception as e:
        logger.error(f"❌ stop_query: {e}")
    await callback.answer()

@dp.callback_query(F.data.startswith("stop_"))
async def stop_query(callback: types.CallbackQuery):
    try:
        q_id = int(callback.data.split("_")[1])
        db.deactivate_query(q_id)
        try:
            await callback.message.edit_text("✅ Остановлен", reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer("✅ Остановлен", reply_markup=main_menu(callback.from_user.id))
    except Exception as e:
        logger.error(f"❌ stop: {e}")
    await callback.answer()

@dp.callback_query(F.data == "stats")
async def show_stats(callback: types.CallbackQuery):
    try:
        queries = db.get_all_active_queries()
        text = f"📊 **Статистика**\n\n🔍 Активных поисков: {len(queries)}\n🗄 Кеш: {len(parser.cache)}\n❌ Ошибок: {parser.total_errors}"
        try:
            await callback.message.edit_text(text, reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer(text, reply_markup=main_menu(callback.from_user.id))
    except Exception as e:
        logger.error(f"❌ stats: {e}")
    await callback.answer()

@dp.callback_query(F.data == "help")
async def show_help(callback: types.CallbackQuery):
    try:
        await callback.message.edit_text(
            "❓ **Помощь**\n\n"
            "1️⃣ Нажми '➕ Добавить поиск'\n"
            "2️⃣ Введи **что ищем**\n"
            "3️⃣ Введи **город** или 'пропустить'\n"
            "4️⃣ Введи **область** или 'пропустить'\n"
            "5️⃣ Введи **цены** или 0\n"
            "6️⃣ Введи **нужные слова** через запятую\n\n"
            "Команды:\n"
            "/start — Главное меню\n"
            "/status — Статус подписки",
            reply_markup=main_menu(callback.from_user.id)
        )
    except Exception as e:
        logger.error(f"❌ help: {e}")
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
            try:
                await callback.message.edit_text(text, reply_markup=main_menu(callback.from_user.id))
            except:
                await callback.message.answer(text, reply_markup=main_menu(callback.from_user.id))
    except Exception as e:
        logger.error(f"❌ logs: {e}")
        try:
            await callback.message.edit_text("📭 Логов нет", reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer("📭 Логов нет", reply_markup=main_menu(callback.from_user.id))
    await callback.answer()

@dp.callback_query(F.data == "back_menu")
async def back_to_menu(callback: types.CallbackQuery):
    try:
        try:
            await callback.message.edit_text("Главное меню:", reply_markup=main_menu(callback.from_user.id))
        except:
            await callback.message.answer("Главное меню:", reply_markup=main_menu(callback.from_user.id))
    except Exception as e:
        logger.error(f"❌ back: {e}")
    await callback.answer()

# ============================================================
# 13. ФОНОВЫЙ ПРОЦЕСС
# ============================================================
async def check_avito_loop():
    logger.info("🔄 Фоновый процесс запущен")
    last_cleanup = datetime.now()
    last_cache_clean = datetime.now()
    
    while True:
        try:
            if (datetime.now() - last_cleanup).days >= 1:
                db.delete_old_seen_ads(30)
                last_cleanup = datetime.now()
            
            if (datetime.now() - last_cache_clean).seconds >= 900:
                parser.cache = {}
                last_cache_clean = datetime.now()
                logger.info("🗄 Кеш очищен")
            
            queries = db.get_all_active_queries()
            if not queries:
                await asyncio.sleep(60)
                continue
            
            logger.info(f"🔍 Проверяем {len(queries)} запросов...")
            batch_ads = []
            
            for q in queries:
                try:
                    q_id, chat_id, keyword, city, region, min_price, max_price, must_words = q
                    sub = db.get_user_subscription(chat_id)
                    if not sub or sub < datetime.now():
                        db.deactivate_query(q_id)
                        continue
                    
                    ads = parser.parse_avito(keyword, city, region, min_price, max_price)
                    found_count = 0
                    
                    for ad in ads:
                        try:
                            if db.is_ad_seen(ad['id']):
                                continue
                            
                            if must_words:
                                description = parser.parse_ad_description(ad['link'])
                                if not check_filters(description, must_words):
                                    continue
                            else:
                                description = ""
                            
                            text = f"🔔 **НОВОЕ ОБЪЯВЛЕНИЕ!**\n\n📌 **{ad['title']}**\n💰 {ad['price_text']}\n🔗 [Ссылка]({ad['link']})"
                            
                            try:
                                if ad['photo']:
                                    await bot.send_photo(chat_id, ad['photo'], caption=text)
                                else:
                                    await bot.send_message(chat_id, text)
                                found_count += 1
                            except Exception as e:
                                logger.error(f"❌ Отправка {chat_id}: {e}")
                            
                            batch_ads.append({
                                'ad_id': ad['id'],
                                'query_id': q_id,
                                'price': ad['price'],
                                'title': ad['title'],
                                'description': description
                            })
                            
                            if len(batch_ads) >= BATCH_SIZE:
                                db.add_seen_ad_batch(batch_ads)
                                batch_ads = []
                            
                        except Exception as e:
                            logger.error(f"❌ Обработка объявления: {e}")
                            continue
                    
                    db.update_query_stats(q_id, found_count)
                    await asyncio.sleep(random.uniform(5, 15))
                    
                except Exception as e:
                    logger.error(f"❌ Обработка запроса: {e}")
                    continue
            
            if batch_ads:
                db.add_seen_ad_batch(batch_ads)
            
            wait_cycle = random.randint(CHECK_INTERVAL_MIN, CHECK_INTERVAL_MAX)
            logger.info(f"⏳ Следующий цикл через {wait_cycle//60} минут")
            await asyncio.sleep(wait_cycle)
            
        except Exception as e:
            logger.error(f"❌ Фоновый процесс: {e}")
            await asyncio.sleep(300)

def check_filters(description, must_words):
    if not must_words:
        return True
    try:
        description_lower = description.lower()
        words = [w.strip().lower() for w in must_words.split(',') if w.strip()]
        return all(word in description_lower for word in words)
    except:
        return False

# ============================================================
# 14. ЗАПУСК
# ============================================================
async def main():
    try:
        logger.info("🚀 Бот запущен!")
        asyncio.create_task(check_avito_loop())
        await dp.start_polling(bot)
    except Exception as e:
        logger.error(f"❌ Критическая ошибка: {e}")
        await asyncio.sleep(10)
        await main()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 Бот остановлен")
    except Exception as e:
        logger.error(f"❌ Фатальная ошибка: {e}")
