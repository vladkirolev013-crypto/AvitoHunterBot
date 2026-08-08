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
from aiogram.fsm import State, StatesGroup
from aiogram.fsm.context import FSMContext
from bs4 import BeautifulSoup
from fake_useragent import UserAgent
from curl_cffi import requests as curl_requests

# ============================================================
# 1. ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ
# ============================================================
TOKEN = os.getenv("TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHECK_INTERVAL_MIN = int(os.getenv("CHECK_INTERVAL_MIN", "180"))
CHECK_INTERVAL_MAX = int(os.getenv("CHECK_INTERVAL_MAX", "420"))
MAX_QUERIES_PER_USER = int(os.getenv("MAX_QUERIES_PER_USER", "10"))

if not TOKEN:
    raise ValueError("❌ TOKEN не задан!")
if not ADMIN_ID:
    raise ValueError("❌ ADMIN_ID не задан!")

# ============================================================
# 2. ЛОГИРОВАНИЕ
# ============================================================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("avito_bot.log"),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)
logger.info("🚀 Бот запускается...")

# ============================================================
# 3. БОТ
# ============================================================
bot = Bot(token=TOKEN)
dp = Dispatcher()

# ============================================================
# 4. ЗАЩИТА И ПАРСИНГ (С КУКИСАМИ, КАПЧЕЙ И БЕСПЛАТНЫМИ ПРОКСИ)
# ============================================================
class AvitoParser:
    def __init__(self):
        self.ua = UserAgent()
        self.session = None
        self.cookies_file = "cookies.pkl"
        self.proxy_list = []
        self.current_proxy = None
        self.last_proxy_check = None
        self.load_cookies()
        self.update_proxy_list()
    
    def load_cookies(self):
        """Загружает куки из файла"""
        try:
            with open(self.cookies_file, "rb") as f:
                self.session = requests.Session()
                self.session.cookies.update(pickle.load(f))
                logger.info("✅ Куки загружены")
        except:
            self.session = requests.Session()
            logger.info("🆕 Новая сессия без куки")
    
    def save_cookies(self):
        """Сохраняет куки в файл"""
        try:
            with open(self.cookies_file, "wb") as f:
                pickle.dump(self.session.cookies, f)
            logger.info("✅ Куки сохранены")
        except Exception as e:
            logger.error(f"❌ Ошибка сохранения куки: {e}")
    
    def update_proxy_list(self):
        """Собирает бесплатные прокси"""
        try:
            # Парсим бесплатные прокси (пример с сайта)
            response = requests.get("https://free-proxy-list.net/", timeout=10)
            soup = BeautifulSoup(response.text, "html.parser")
            rows = soup.find("table", class_="table").find_all("tr")[1:]
            self.proxy_list = []
            for row in rows:
                cols = row.find_all("td")
                if len(cols) >= 8:
                    ip = cols[0].text.strip()
                    port = cols[1].text.strip()
                    if cols[6].text.strip() == "yes":  # HTTPS
                        self.proxy_list.append(f"http://{ip}:{port}")
            self.last_proxy_check = datetime.now()
            logger.info(f"🔄 Загружено {len(self.proxy_list)} прокси")
        except Exception as e:
            logger.error(f"❌ Ошибка загрузки прокси: {e}")
            self.proxy_list = []
    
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
    
    def get_next_proxy(self):
        """Возвращает следующий рабочий прокси"""
        if not self.proxy_list:
            self.update_proxy_list()
            if not self.proxy_list:
                return None
        
        # Берём случайный прокси из списка
        proxy = random.choice(self.proxy_list)
        self.current_proxy = proxy
        return {"http": proxy, "https": proxy}
    
    def wait_before_request(self):
        time.sleep(random.uniform(3, 8))
    
    def parse_avito(self, keyword, city=None, min_price=None, max_price=None):
        """Парсит Avito с защитой и переключением при капче"""
        try:
            base_url = "https://www.avito.ru"
            if city and city not in ["Россия", "россия"]:
                url = f"{base_url}/{city}?q={keyword}"
            else:
                url = f"{base_url}/rossiya?q={keyword}"

            if min_price and min_price > 0:
                url += f"&p={min_price}"
            if max_price and max_price > 0:
                url += f"&pmax={max_price}"

            # Пробуем 3 разных способа парсинга
            methods = [
                self._parse_requests,
                self._parse_curl,
                self._parse_requests_with_proxy
            ]
            
            for method in methods:
                try:
                    result = method(url)
                    if result is not None:
                        return result
                except Exception as e:
                    logger.error(f"❌ Ошибка метода {method.__name__}: {e}")
                    continue
            
            logger.error("❌ Все методы парсинга провалились")
            return []
            
        except Exception as e:
            logger.error(f"❌ Ошибка парсинга: {e}")
            return []
    
    def _parse_requests(self, url):
        """Метод 1: Обычный requests с кукисами"""
        try:
            self.wait_before_request()
            response = self.session.get(url, headers=self.get_headers(), timeout=15)
            self.save_cookies()
            
            if "captcha" in response.text.lower() or "проверка" in response.text.lower():
                logger.warning("⚠️ Капча (requests)")
                return None
            
            return self._extract_items(response.text)
        except Exception as e:
            logger.error(f"❌ Ошибка requests: {e}")
            return None
    
    def _parse_curl(self, url):
        """Метод 2: curl_cffi (имитирует реальный браузер)"""
        try:
            self.wait_before_request()
            response = curl_requests.get(
                url,
                headers=self.get_headers(),
                timeout=15,
                impersonate="chrome110"
            )
            
            if "captcha" in response.text.lower() or "проверка" in response.text.lower():
                logger.warning("⚠️ Капча (curl)")
                return None
            
            return self._extract_items(response.text)
        except Exception as e:
            logger.error(f"❌ Ошибка curl: {e}")
            return None
    
    def _parse_requests_with_proxy(self, url):
        """Метод 3: requests с бесплатным прокси"""
        try:
            proxy = self.get_next_proxy()
            if not proxy:
                return None
            
            self.wait_before_request()
            response = self.session.get(
                url,
                headers=self.get_headers(),
                proxies=proxy,
                timeout=20
            )
            
            if "captcha" in response.text.lower() or "проверка" in response.text.lower():
                logger.warning(f"⚠️ Капча (прокси) — меняем прокси")
                # Удаляем нерабочий прокси из списка
                if self.current_proxy in self.proxy_list:
                    self.proxy_list.remove(self.current_proxy)
                return None
            
            self.save_cookies()
            return self._extract_items(response.text)
        except Exception as e:
            logger.error(f"❌ Ошибка с прокси: {e}")
            if self.current_proxy in self.proxy_list:
                self.proxy_list.remove(self.current_proxy)
            return None
    
    def _extract_items(self, html):
        """Извлекает объявления из HTML"""
        try:
            soup = BeautifulSoup(html, "html.parser")
            items = soup.find_all("div", class_="iva-item-content")
            result = []
            
            for item in items[:5]:
                try:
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
        """Парсит описание объявления"""
        try:
            self.wait_before_request()
            response = self.session.get(url, headers=self.get_headers(), timeout=15)
            soup = BeautifulSoup(response.text, "html.parser")
            
            desc_tag = soup.find("div", class_="item-description")
            if not desc_tag:
                desc_tag = soup.find("div", {"data-marker": "item-view/item-description"})
            
            if desc_tag:
                return desc_tag.get_text(strip=True)[:1000]
            return ""
        except Exception as e:
            logger.error(f"❌ Ошибка описания: {e}")
            return ""

parser = AvitoParser()

# ============================================================
# 5. БАЗА ДАННЫХ (СОХРАНЕНИЕ ВСЕХ ПОДПИСЧИКОВ)
# ============================================================
class Database:
    def __init__(self):
        self.conn = None
        self.cursor = None
        self.connect()
        self.init_tables()

    def connect(self):
        try:
            self.conn = sqlite3.connect("avito_bot.db", check_same_thread=False)
            self.cursor = self.conn.cursor()
            logger.info("✅ Подключение к БД установлено")
        except Exception as e:
            logger.error(f"❌ Ошибка БД: {e}")
            time.sleep(5)
            self.connect()

    def init_tables(self):
        try:
            # Таблица пользователей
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
            
            # Таблица запросов (подписчиков с их настройками)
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
            
            # Таблица просмотренных объявлений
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
            logger.info("✅ Таблицы БД созданы")
        except Exception as e:
            logger.error(f"❌ Ошибка создания таблиц: {e}")

    # ===== ПОЛЬЗОВАТЕЛИ =====
    def add_user(self, chat_id, username, full_name):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO users (chat_id, username, full_name, registered_at) VALUES (?, ?, ?, ?)",
                (chat_id, username or "Unknown", full_name or "Unknown", datetime.now().isoformat())
            )
            self.conn.commit()
        except Exception as e:
            logger.error(f"❌ Ошибка добавления пользователя: {e}")
    
    def get_user(self, chat_id):
        try:
            self.cursor.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,))
            return self.cursor.fetchone()
        except Exception as e:
            logger.error(f"❌ Ошибка получения пользователя: {e}")
            return None
    
    def get_all_users(self):
        try:
            self.cursor.execute("SELECT chat_id, username FROM users")
            return self.cursor.fetchall()
        except Exception as e:
            logger.error(f"❌ Ошибка получения всех пользователей: {e}")
            return []
    
    def get_user_subscription(self, chat_id):
        try:
            self.cursor.execute("SELECT subscription_until FROM users WHERE chat_id = ?", (chat_id,))
            result = self.cursor.fetchone()
            if result and result[0]:
                return datetime.fromisoformat(result[0])
            return None
        except Exception as e:
            logger.error(f"❌ Ошибка получения подписки: {e}")
            return None
    
    def set_subscription(self, chat_id, days):
        try:
            new_date = datetime.now() + timedelta(days=days)
            self.cursor.execute("UPDATE users SET subscription_until = ? WHERE chat_id = ?", (new_date.isoformat(), chat_id))
            self.conn.commit()
            return new_date
        except Exception as e:
            logger.error(f"❌ Ошибка установки подписки: {e}")
            return None

    # ===== ЗАПРОСЫ (сохраняются все подписчики) =====
    def get_user_queries(self, chat_id):
        try:
            self.cursor.execute(
                "SELECT id, keyword, city, min_price, max_price, must_words, is_active, created_at, last_check, check_count, found_count FROM queries WHERE chat_id = ? ORDER BY created_at DESC",
                (chat_id,)
            )
            return self.cursor.fetchall()
        except Exception as e:
            logger.error(f"❌ Ошибка получения запросов: {e}")
            return []
    
    def get_all_active_queries(self):
        try:
            self.cursor.execute(
                "SELECT id, chat_id, keyword, city, min_price, max_price, must_words FROM queries WHERE is_active = 1"
            )
            return self.cursor.fetchall()
        except Exception as e:
            logger.error(f"❌ Ошибка получения всех запросов: {e}")
            return []
    
    def get_active_query_count(self, chat_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
            return self.cursor.fetchone()[0]
        except Exception as e:
            logger.error(f"❌ Ошибка подсчёта: {e}")
            return 0
    
    def add_query(self, chat_id, keyword, city, min_price, max_price, must_words):
        try:
            self.cursor.execute("""
                INSERT INTO queries (chat_id, keyword, city, min_price, max_price, must_words, created_at, last_check)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (chat_id, keyword, city, min_price, max_price, must_words, datetime.now().isoformat(), datetime.now().isoformat()))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as e:
            logger.error(f"❌ Ошибка добавления запроса: {e}")
            return None
    
    def deactivate_query(self, query_id):
        try:
            self.cursor.execute("UPDATE queries SET is_active = 0 WHERE id = ?", (query_id,))
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"❌ Ошибка остановки: {e}")
            return False
    
    def update_query_stats(self, query_id, found_count=0):
        try:
            self.cursor.execute(
                "UPDATE queries SET last_check = ?, check_count = check_count + 1, found_count = found_count + ? WHERE id = ?",
                (datetime.now().isoformat(), found_count, query_id)
            )
            self.conn.commit()
        except Exception as e:
            logger.error(f"❌ Ошибка обновления: {e}")

    # ===== ПРОСМОТРЕННЫЕ ОБЪЯВЛЕНИЯ =====
    def add_seen_ad(self, ad_id, query_id, price, title, description=""):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO seen_ads (ad_id, query_id, seen_at, price, title, description) VALUES (?, ?, ?, ?, ?, ?)",
                (ad_id, query_id, datetime.now().isoformat(), price, title, description[:500] if description else "")
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"❌ Ошибка сохранения: {e}")
            return False
    
    def is_ad_seen(self, ad_id):
        try:
            self.cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad_id,))
            return self.cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"❌ Ошибка проверки: {e}")
            return True
    
    def delete_old_seen_ads(self, days=30):
        try:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat()
            self.cursor.execute("DELETE FROM seen_ads WHERE seen_at < ?", (cutoff,))
            self.conn.commit()
            logger.info(f"✅ Удалены старые объявления ({days} дней)")
        except Exception as e:
            logger.error(f"❌ Ошибка удаления: {e}")

db = Database()

# ============================================================
# 6. КЛАВИАТУРЫ
# ============================================================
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

# ============================================================
# 7. ОБРАБОТЧИКИ КОМАНД
# ============================================================
class AddQueryStates(StatesGroup):
    keyword = State()
    city = State()
    min_price = State()
    max_price = State()
    must_words = State()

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
            f"➕ Добавь поиск и получай новые объявления с фильтрацией.",
            reply_markup=main_menu()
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
# 8. ОБРАБОТЧИКИ ДОБАВЛЕНИЯ ПОИСКА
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
            await callback.message.edit_text("🔍 **Что ищем?** (например: iPhone 14)")
        except:
            await callback.message.answer("🔍 **Что ищем?** (например: iPhone 14)")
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
        await state.set_state(AddQueryStates.min_price)
        await message.answer("💰 **Мин. цена** (или 0)")
    except Exception as e:
        logger.error(f"❌ city: {e}")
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
            data.get('min_price'),
            data.get('max_price'),
            must_words
        )
        await state.clear()
        if query_id:
            filter_text = f"🔍 Фильтр: {must_words}" if must_words else "🔍 Без фильтра"
            await message.answer(
                f"✅ **Поиск добавлен!**\n\n"
                f"🔍 {data.get('keyword', '')}\n"
                f"📍 {data.get('city') or 'Россия'}\n"
                f"💰 {data.get('min_price') or '0'} - {data.get('max_price') or '∞'}\n"
                f"{filter_text}",
                reply_markup=main_menu()
            )
        else:
            await message.answer("❌ Ошибка сохранения", reply_markup=main_menu())
    except Exception as e:
        logger.error(f"❌ must_words: {e}")
        await state.clear()

# ============================================================
# 9. ОСТАЛЬНЫЕ CALLBACK-ОБРАБОТЧИКИ
# ============================================================
@dp.callback_query(F.data == "my_queries")
async def show_queries(callback: types.CallbackQuery):
    try:
        queries = db.get_user_queries(callback.from_user.id)
        if not queries:
            await callback.message.edit_text("📭 Нет поисков", reply_markup=main_menu())
            await callback.answer()
            return
        text = "📋 **Ваши поиски:**\n\n"
        for q in queries:
            status = "✅" if q[6] == 1 else "⏹"
            filter_text = f"🔍 {q[5]}" if q[5] else "🔍 Без фильтра"
            text += f"{status} **ID {q[0]}** | {q[1]}\n"
            text += f"   📍 {q[2] or 'Россия'} | 💰 {q[3] or '0'} - {q[4] or '∞'}\n"
            text += f"   {filter_text}\n"
            text += f"   Проверок: {q[8]} | Найдено: {q[9]}\n\n"
        await callback.message.edit_text(text, reply_markup=main_menu())
    except Exception as e:
        logger.error(f"❌ my_queries: {e}")
        try:
            await callback.message.edit_text("📭 Нет поисков", reply_markup=main_menu())
        except:
            await callback.message.answer("📭 Нет поисков", reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "stop_query")
async def stop_query_start(callback: types.CallbackQuery):
    try:
        queries = db.get_user_queries(callback.from_user.id)
        active = [q for q in queries if q[6] == 1]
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
            await callback.message.edit_text("✅ Остановлен", reply_markup=main_menu())
        except:
            await callback.message.answer("✅ Остановлен", reply_markup=main_menu())
    except Exception as e:
        logger.error(f"❌ stop: {e}")
    await callback.answer()

@dp.callback_query(F.data == "stats")
async def show_stats(callback: types.CallbackQuery):
    try:
        users = db.get_all_users()
        queries = db.get_all_active_queries()
        text = (
            f"📊 **Статистика**\n\n"
            f"👥 Пользователей: {len(users)}\n"
            f"🔍 Активных поисков: {len(queries)}"
        )
        try:
            await callback.message.edit_text(text, reply_markup=main_menu())
        except:
            await callback.message.answer(text, reply_markup=main_menu())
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
            "4️⃣ Введи **цены** или 0\n"
            "5️⃣ Введи **нужные слова** через запятую\n\n"
            "/start — Главное меню\n/status — Статус подписки",
            reply_markup=main_menu()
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
                await callback.message.edit_text(text, reply_markup=main_menu())
            except:
                await callback.message.answer(text, reply_markup=main_menu())
    except Exception as e:
        logger.error(f"❌ logs: {e}")
        try:
            await callback.message.edit_text("📭 Логов нет", reply_markup=main_menu())
        except:
            await callback.message.answer("📭 Логов нет", reply_markup=main_menu())
    await callback.answer()

@dp.callback_query(F.data == "back_menu")
async def back_to_menu(callback: types.CallbackQuery):
    try:
        try:
            await callback.message.edit_text("Главное меню:", reply_markup=main_menu())
        except:
            await callback.message.answer("Главное меню:", reply_markup=main_menu())
    except Exception as e:
        logger.error(f"❌ back: {e}")
    await callback.answer()

# ============================================================
# 10. ФОНОВЫЙ ПРОЦЕСС (СОХРАНЯЕТ ПОДПИСЧИКОВ)
# ============================================================
async def check_avito_loop():
    logger.info("🔄 Фоновый процесс запущен")
    last_cleanup = datetime.now()
    last_proxy_update = datetime.now()

    while True:
        try:
            # Обновляем прокси раз в час
            if (datetime.now() - last_proxy_update).seconds >= 3600:
                parser.update_proxy_list()
                last_proxy_update = datetime.now()

            # Удаляем старые объявления раз в сутки
            if (datetime.now() - last_cleanup).days >= 1:
                db.delete_old_seen_ads(30)
                last_cleanup = datetime.now()

            # Получаем все активные запросы всех пользователей
            queries = db.get_all_active_queries()
            
            if not queries:
                logger.info("⏳ Нет активных запросов")
                await asyncio.sleep(60)
                continue

            logger.info(f"🔍 Проверяем {len(queries)} запросов...")

            for q in queries:
                try:
                    q_id, chat_id, keyword, city, min_price, max_price, must_words = q

                    # Проверка подписки
                    sub = db.get_user_subscription(chat_id)
                    if not sub or sub < datetime.now():
                        db.deactivate_query(q_id)
                        continue

                    # Парсинг
                    ads = parser.parse_avito(keyword, city, min_price, max_price)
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
                                logger.error(f"❌ Отправка {chat_id}: {e}")

                            db.add_seen_ad(ad['id'], q_id, ad['price'], ad['title'], description)
                        except Exception as e:
                            logger.error(f"❌ Обработка объявления: {e}")
                            continue

                    db.update_query_stats(q_id, found_count)
                except Exception as e:
                    logger.error(f"❌ Обработка запроса: {e}")
                    continue

            wait_time = random.randint(CHECK_INTERVAL_MIN, CHECK_INTERVAL_MAX)
            logger.info(f"⏳ Следующая проверка через {wait_time//60} минут")
            await asyncio.sleep(wait_time)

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
# 11. ЗАПУСК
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
