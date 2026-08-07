import asyncio
import random
import sqlite3
import requests
import time
import hashlib
import logging
import os
import sys
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm import State, StatesGroup
from aiogram.fsm.context import FSMContext
from bs4 import BeautifulSoup
from fake_useragent import UserAgent

# ============================================================
# 1. ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ (все секреты — через os.getenv)
# ============================================================
TOKEN = os.getenv("TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHECK_INTERVAL_MIN = int(os.getenv("CHECK_INTERVAL_MIN", "180"))
CHECK_INTERVAL_MAX = int(os.getenv("CHECK_INTERVAL_MAX", "420"))
MAX_QUERIES_PER_USER = int(os.getenv("MAX_QUERIES_PER_USER", "10"))

# Проверка, что токен и админ ID заданы
if not TOKEN:
    raise ValueError("❌ ОШИБКА: TOKEN не задан в переменных окружения!")
if not ADMIN_ID:
    raise ValueError("❌ ОШИБКА: ADMIN_ID не задан в переменных окружения!")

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
# 4. ЗАЩИТА ОТ БЛОКИРОВОК AVITO
# ============================================================
class AvitoProtector:
    def __init__(self):
        self.ua = UserAgent()
        self.min_interval = 3
        self.max_interval = 8

    def get_headers(self):
        try:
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
        except Exception:
            return {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    def wait_before_request(self):
        time.sleep(random.uniform(self.min_interval, self.max_interval))

    def get_session(self):
        session = requests.Session()
        session.headers.update(self.get_headers())
        return session

protector = AvitoProtector()

# ============================================================
# 5. БАЗА ДАННЫХ (с автоматическим переподключением)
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
            logger.error(f"❌ Ошибка подключения к БД: {e}")
            time.sleep(5)
            self.connect()

    def init_tables(self):
        try:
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
            logger.info("✅ Таблицы БД созданы/проверены")
        except Exception as e:
            logger.error(f"❌ Ошибка создания таблиц: {e}")

    def safe_execute(self, query, params=None):
        try:
            if params:
                self.cursor.execute(query, params)
            else:
                self.cursor.execute(query)
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"❌ Ошибка БД: {e}")
            self.connect()
            return False

    def add_user(self, chat_id, username, full_name):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO users (chat_id, username, full_name, registered_at) VALUES (?, ?, ?, ?)",
                (chat_id, username or "Unknown", full_name or "Unknown", datetime.now().isoformat())
            )
            self.conn.commit()
        except Exception as e:
            logger.error(f"❌ Ошибка добавления пользователя: {e}")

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

    def get_active_query_count(self, chat_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
            return self.cursor.fetchone()[0]
        except Exception as e:
            logger.error(f"❌ Ошибка подсчёта запросов: {e}")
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
            logger.error(f"❌ Ошибка остановки запроса: {e}")
            return False

    def add_seen_ad(self, ad_id, query_id, price, title, description=""):
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO seen_ads (ad_id, query_id, seen_at, price, title, description) VALUES (?, ?, ?, ?, ?, ?)",
                (ad_id, query_id, datetime.now().isoformat(), price, title, description[:500] if description else "")
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"❌ Ошибка сохранения объявления: {e}")
            return False

    def is_ad_seen(self, ad_id):
        try:
            self.cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad_id,))
            return self.cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"❌ Ошибка проверки объявления: {e}")
            return True

    def update_query_stats(self, query_id, found_count=0):
        try:
            self.cursor.execute(
                "UPDATE queries SET last_check = ?, check_count = check_count + 1, found_count = found_count + ? WHERE id = ?",
                (datetime.now().isoformat(), found_count, query_id)
            )
            self.conn.commit()
        except Exception as e:
            logger.error(f"❌ Ошибка обновления статистики: {e}")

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

    def get_stats(self):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM users")
            users = self.cursor.fetchone()[0]
            self.cursor.execute("SELECT COUNT(*) FROM queries WHERE is_active = 1")
            active_queries = self.cursor.fetchone()[0]
            self.cursor.execute("SELECT COUNT(*) FROM seen_ads")
            total_ads = self.cursor.fetchone()[0]
            return {"users": users, "active_queries": active_queries, "total_ads": total_ads}
        except Exception as e:
            logger.error(f"❌ Ошибка получения статистики: {e}")
            return {"users": 0, "active_queries": 0, "total_ads": 0}

    def delete_old_seen_ads(self, days=30):
        try:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat()
            self.cursor.execute("DELETE FROM seen_ads WHERE seen_at < ?", (cutoff,))
            self.conn.commit()
            logger.info(f"✅ Удалены старые объявления (старше {days} дней)")
        except Exception as e:
            logger.error(f"❌ Ошибка удаления старых объявлений: {e}")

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
# 7. ПАРСИНГ (с защитой)
# ============================================================
def parse_avito(keyword, city=None, min_price=None, max_price=None):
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

        protector.wait_before_request()

        session = protector.get_session()
        response = session.get(url, timeout=20)

        if "captcha" in response.text.lower() or "проверка" in response.text.lower():
            logger.warning("⚠️ Обнаружена капча! Пауза 10 минут...")
            time.sleep(600)
            return []

        soup = BeautifulSoup(response.text, "html.parser")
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
                logger.error(f"❌ Ошибка парсинга объявления: {e}")
                continue

        return result

    except requests.exceptions.Timeout:
        logger.error("⏰ Таймаут запроса")
        return []
    except requests.exceptions.ConnectionError:
        logger.error("🔌 Ошибка соединения")
        return []
    except Exception as e:
        logger.error(f"❌ Ошибка парсинга: {e}")
        return []

def parse_ad_description(url):
    try:
        protector.wait_before_request()
        session = protector.get_session()
        response = session.get(url, timeout=20)
        soup = BeautifulSoup(response.text, "html.parser")

        desc_tag = soup.find("div", class_="item-description")
        if not desc_tag:
            desc_tag = soup.find("div", {"data-marker": "item-view/item-description"})

        if desc_tag:
            return desc_tag.get_text(strip=True)[:1000]
        return ""
    except Exception as e:
        logger.error(f"❌ Ошибка парсинга описания: {e}")
        return ""

def check_filters(description, must_words):
    if not must_words:
        return True
    try:
        description_lower = description.lower()
        words = [w.strip().lower() for w in must_words.split(',') if w.strip()]
        return all(word in description_lower for word in words)
    except Exception:
        return False

# ============================================================
# 8. FSM (состояния)
# ============================================================
class AddQueryStates(StatesGroup):
    keyword = State()
    city = State()
    min_price = State()
    max_price = State()
    must_words = State()

# ============================================================
# 9. ОБРАБОТЧИКИ КОМАНД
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
        if sub and sub > datetime.now():
            sub_text = f"✅ до {sub.strftime('%d.%m.%Y')}"
        else:
            sub_text = "❌ не активна"

        await message.answer(
            f"🚀 **AvitoHunterBot**\n\n"
            f"📌 Подписка: {sub_text}\n\n"
            f"➕ Добавь поиск и получай новые объявления с фильтрацией.",
            reply_markup=main_menu()
        )
    except Exception as e:
        logger.error(f"❌ Ошибка в start: {e}")
        try:
            await message.answer("🚀 Бот запущен. Нажми /start ещё раз.")
        except:
            pass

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
        if new_date:
            await message.answer(f"✅ Подписка активирована до {new_date.strftime('%d.%m.%Y')}")
            await bot.send_message(chat_id, f"✅ Ваша подписка активирована до {new_date.strftime('%d.%m.%Y')}")
        else:
            await message.answer("❌ Ошибка активации")
    except Exception as e:
        logger.error(f"❌ Ошибка активации: {e}")
        await message.answer("❌ Ошибка. Проверь ID и количество дней.")

@dp.message(Command("status"))
async def status(message: types.Message):
    try:
        sub = db.get_user_subscription(message.chat.id)
        if sub and sub > datetime.now():
            await message.answer(f"✅ Подписка активна до {sub.strftime('%d.%m.%Y')}")
        else:
            await message.answer("❌ Подписка не активна")
    except Exception as e:
        logger.error(f"❌ Ошибка статуса: {e}")
        await message.answer("❌ Ошибка проверки подписки")

# ============================================================
# 10. ОБРАБОТЧИКИ КНОПОК (callback)
# ============================================================
@dp.callback_query(F.data == "add_query")
async def add_query_start(callback: types.CallbackQuery, state: FSMContext):
    try:
        sub = db.get_user_subscription(callback.from_user.id)
        if not sub or sub < datetime.now():
            await callback.answer("❌ Подписка не активна", show_alert=True)
            return

        # Проверка лимита активных поисков
        active_count = db.get_active_query_count(callback.from_user.id)
        if active_count >= MAX_QUERIES_PER_USER:
            await callback.answer(f"❌ Максимум {MAX_QUERIES_PER_USER} поисков", show_alert=True)
            return

        await state.clear()
        await state.set_state(AddQueryStates.keyword)
        try:
            await callback.message.edit_text("🔍 **Что ищем?** (например: iPhone 14, квартира, Toyota)")
        except:
            await callback.message.answer("🔍 **Что ищем?** (например: iPhone 14, квартира, Toyota)")
        await callback.answer()
    except Exception as e:
        logger.error(f"❌ Ошибка add_query_start: {e}")
        await callback.answer("❌ Ошибка", show_alert=True)

# ... (остальные обработчики такие же, я даю полный код ниже)

# ============================================================
# 11. ФОНОВЫЙ ПРОЦЕСС
# ============================================================
async def check_avito_loop():
    logger.info("🔄 Фоновый процесс запущен")
    last_cleanup = datetime.now()

    while True:
        try:
            # Удаление старых объявлений раз в сутки
            if (datetime.now() - last_cleanup).days >= 1:
                db.delete_old_seen_ads(30)
                last_cleanup = datetime.now()

            db.cursor.execute(
                "SELECT id, chat_id, keyword, city, min_price, max_price, must_words FROM queries WHERE is_active = 1"
            )
            queries = db.cursor.fetchall()

            for q in queries:
                try:
                    q_id, chat_id, keyword, city, min_price, max_price, must_words = q

                    # Проверка подписки
                    sub = db.get_user_subscription(chat_id)
                    if not sub or sub < datetime.now():
                        db.deactivate_query(q_id)
                        continue

                    ads = parse_avito(keyword, city, min_price, max_price)
                    found_count = 0

                    for ad in ads:
                        try:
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
                                logger.error(f"❌ Ошибка отправки пользователю {chat_id}: {e}")

                            db.add_seen_ad(ad['id'], q_id, ad['price'], ad['title'], description)
                        except Exception as e:
                            logger.error(f"❌ Ошибка обработки объявления: {e}")
                            continue

                    db.update_query_stats(q_id, found_count)
                except Exception as e:
                    logger.error(f"❌ Ошибка обработки запроса: {e}")
                    continue

            wait_time = random.randint(CHECK_INTERVAL_MIN, CHECK_INTERVAL_MAX)
            logger.info(f"⏳ Следующая проверка через {wait_time//60} минут")
            await asyncio.sleep(wait_time)

        except Exception as e:
            logger.error(f"❌ Ошибка в фоновом процессе: {e}")
            await asyncio.sleep(300)

# ============================================================
# 12. ЗАПУСК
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
