import asyncio
import random
import sqlite3
from datetime import datetime
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import logging
import requests
from bs4 import BeautifulSoup

# ========== НАСТРОЙКИ ==========
TOKEN = "8765592284:AAFBd9UL8ld_KxxpFdj20aZvu4u2CLO2Ogk"
bot = Bot(token=TOKEN)
dp = Dispatcher()
logging.basicConfig(level=logging.INFO)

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

# ========== FSM (States) ==========
class AddQueryStates(StatesGroup):
    waiting_for_keyword = State()
    waiting_for_city = State()
    waiting_for_min_price = State()
    waiting_for_max_price = State()

# ========== КЛАВИАТУРЫ ==========
def main_menu_keyboard():
    buttons = [
        [InlineKeyboardButton(text="➕ Добавить поиск", callback_data="add_query")],
        [InlineKeyboardButton(text="📋 Мои поиски", callback_data="my_queries")],
        [InlineKeyboardButton(text="⏹ Остановить поиск", callback_data="stop_query")],
        [InlineKeyboardButton(text="❓ Помощь", callback_data="help")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ========== User-Agent для маскировки ==========
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
]

# ========== ФУНКЦИЯ ПАРСИНГА С ФИЛЬТРАЦИЕЙ ==========
def parse_avito(keyword, city=None, min_price=None, max_price=None):
    """Парсит Avito с фильтрацией и защитой"""
    # Строим URL
    base_url = "https://www.avito.ru"
    if city:
        url = f"{base_url}/{city}?q={keyword}"
    else:
        url = f"{base_url}/rossiya?q={keyword}"
    
    if min_price:
        url += f"&p={min_price}"
    if max_price:
        url += f"&pmax={max_price}"
    
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9",
        "Accept-Language": "ru-RU,ru;q=0.8",
    }
    
    try:
        time.sleep(random.uniform(3, 6))
        response = requests.get(url, headers=headers, timeout=15)
        
        if "captcha" in response.text.lower():
            logging.warning("⚠️ Обнаружена капча!")
            return []
        
        soup = BeautifulSoup(response.text, "html.parser")
        items = soup.find_all("div", class_="iva-item-content")
        result = []
        
        for item in items[:5]:  # Максимум 5 объявлений за раз
            title_tag = item.find("a", class_="iva-item-title")
            price_tag = item.find("span", class_="price-text")
            link_tag = item.find("a", class_="iva-item-title")
            photo_tag = item.find("img", class_="photo-image")
            ad_id = item.get("data-item-id")
            
            if title_tag and price_tag and link_tag:
                title = title_tag.get_text(strip=True)
                price = price_tag.get_text(strip=True)
                link = "https://avito.ru" + link_tag.get("href", "")
                photo = photo_tag.get("src") if photo_tag else None
                
                result.append({
                    "id": ad_id or str(hash(link)),
                    "title": title,
                    "price": price,
                    "link": link,
                    "photo": photo,
                })
        
        return result
    except Exception as e:
        logging.error(f"Парсинг ошибка: {e}")
        return []

# ========== ХЭНДЛЕРЫ ==========
@dp.message(Command("start"))
async def start(message: types.Message):
    chat_id = message.chat.id
    username = message.from_user.username or "Unknown"
    
    cursor.execute("INSERT OR IGNORE INTO users (chat_id, username, registered_at) VALUES (?, ?, ?)",
                   (chat_id, username, datetime.now().isoformat()))
    conn.commit()
    
    await message.answer(
        f"🚀 Привет, {message.from_user.first_name}!\n\n"
        "Я супер-мега бот для мониторинга Avito.\n\n"
        "📌 Что я умею:\n"
        "• Отслеживаю несколько поисковых запросов\n"
        "• Фильтрую по цене и городу\n"
        "• Присылаю фото и ссылки на новые объявления\n"
        "• Не даю дубликатов\n"
        "• Работаю даже при блокировках\n\n"
        "Нажми '➕ Добавить поиск', чтобы начать.",
        reply_markup=main_menu_keyboard()
    )

@dp.callback_query(F.data == "add_query")
async def add_query_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "🔍 Введите ключевое слово для поиска (например, 'iPhone 14'):"
    )
    await state.set_state(AddQueryStates.waiting_for_keyword)
    await callback.answer()

@dp.message(AddQueryStates.waiting_for_keyword)
async def add_query_keyword(message: types.Message, state: FSMContext):
    await state.update_data(keyword=message.text.strip())
    await message.answer("📍 Введите город (или отправьте 'пропустить' для поиска по всей России):")
    await state.set_state(AddQueryStates.waiting_for_city)

@dp.message(AddQueryStates.waiting_for_city)
async def add_query_city(message: types.Message, state: FSMContext):
    city = None if message.text.lower() == "пропустить" else message.text.strip()
    await state.update_data(city=city)
    await message.answer("💰 Введите минимальную цену (или 0 для пропуска):")
    await state.set_state(AddQueryStates.waiting_for_min_price)

@dp.message(AddQueryStates.waiting_for_min_price)
async def add_query_min_price(message: types.Message, state: FSMContext):
    try:
        min_price = int(message.text.strip())
        await state.update_data(min_price=min_price if min_price > 0 else None)
        await message.answer("💰 Введите максимальную цену (или 0 для пропуска):")
        await state.set_state(AddQueryStates.waiting_for_max_price)
    except ValueError:
        await message.answer("❌ Введите число!")

@dp.message(AddQueryStates.waiting_for_max_price)
async def add_query_max_price(message: types.Message, state: FSMContext):
    try:
        max_price = int(message.text.strip())
        data = await state.get_data()
        chat_id = message.chat.id
        
        cursor.execute("""
            INSERT INTO queries (chat_id, keyword, city, min_price, max_price, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (chat_id, data['keyword'], data['city'], data['min_price'], 
              max_price if max_price > 0 else None, datetime.now().isoformat()))
        conn.commit()
        
        await state.clear()
        await message.answer(
            f"✅ Поиск добавлен!\n\n"
            f"🔍 Запрос: {data['keyword']}\n"
            f"📍 Город: {data['city'] or 'Россия'}\n"
            f"💰 Цена: от {data['min_price'] or '0'} до {max_price or '∞'}",
            reply_markup=main_menu_keyboard()
        )
    except ValueError:
        await message.answer("❌ Введите число!")

@dp.callback_query(F.data == "my_queries")
async def show_queries(callback: types.CallbackQuery):
    chat_id = callback.from_user.id
    cursor.execute("""
        SELECT id, keyword, city, min_price, max_price, is_active 
        FROM queries WHERE chat_id = ? AND is_active = 1
    """, (chat_id,))
    queries = cursor.fetchall()
    
    if not queries:
        await callback.message.edit_text(
            "📭 У вас нет активных поисков. Добавьте новый через меню.",
            reply_markup=main_menu_keyboard()
        )
        await callback.answer()
        return
    
    text = "📋 **Ваши активные поиски:**\n\n"
    for q in queries:
        text += f"🔹 ID: {q[0]} | {q[1]}\n"
        text += f"   📍 {q[2] or 'Россия'} | 💰 {q[3] or '0'} - {q[4] or '∞'}\n\n"
    
    await callback.message.edit_text(text, reply_markup=main_menu_keyboard())
    await callback.answer()

@dp.callback_query(F.data == "stop_query")
async def stop_query_start(callback: types.CallbackQuery):
    chat_id = callback.from_user.id
    cursor.execute("SELECT id, keyword FROM queries WHERE chat_id = ? AND is_active = 1", (chat_id,))
    queries = cursor.fetchall()
    
    if not queries:
        await callback.message.edit_text("📭 Нет активных поисков для остановки.")
        await callback.answer()
        return
    
    buttons = []
    for q in queries:
        buttons.append([InlineKeyboardButton(
            text=f"⏹ {q[1]} (ID: {q[0]})",
            callback_data=f"stop_{q[0]}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back")])
    
    await callback.message.edit_text(
        "Выберите поиск для остановки:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("stop_"))
async def stop_query_confirm(callback: types.CallbackQuery):
    query_id = int(callback.data.split("_")[1])
    cursor.execute("UPDATE queries SET is_active = 0 WHERE id = ?", (query_id,))
    conn.commit()
    await callback.message.edit_text(
        "✅ Поиск остановлен.",
        reply_markup=main_menu_keyboard()
    )
    await callback.answer()

@dp.callback_query(F.data == "help")
async def help_cmd(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "❓ **Помощь**\n\n"
        "1️⃣ Нажми '➕ Добавить поиск'\n"
        "2️⃣ Введи ключевое слово (обязательно)\n"
        "3️⃣ Введи город или 'пропустить'\n"
        "4️⃣ Введи цены или 0 для пропуска\n\n"
        "Бот сам проверит новые объявления и пришлёт уведомления с фото.\n"
        "Если не приходят уведомления — Avito поменял верстку, нужно обновить код.",
        reply_markup=main_menu_keyboard()
    )
    await callback.answer()

@dp.callback_query(F.data == "back")
async def back_menu(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "Главное меню:",
        reply_markup=main_menu_keyboard()
    )
    await callback.answer()

# ========== ФОНОВЫЙ ПРОЦЕСС ПРОВЕРКИ ==========
async def check_avito_loop():
    while True:
        try:
            cursor.execute("""
                SELECT q.id, q.chat_id, q.keyword, q.city, q.min_price, q.max_price 
                FROM queries q WHERE q.is_active = 1
            """)
            queries = cursor.fetchall()
            
            for query in queries:
                q_id, chat_id, keyword, city, min_price, max_price = query
                ads = parse_avito(keyword, city, min_price, max_price)
                
                for ad in ads:
                    # Проверяем, не видели ли это объявление
                    cursor.execute("SELECT id FROM seen_ads WHERE ad_id = ?", (ad['id'],))
                    if cursor.fetchone():
                        continue
                    
                    # Отправляем уведомление
                    text = f"🔔 **НОВОЕ ОБЪЯВЛЕНИЕ!**\n\n"
                    text += f"📌 **{ad['title']}**\n"
                    text += f"💰 {ad['price']}\n"
                    text += f"🔗 [Ссылка]({ad['link']})"
                    
                    try:
                        if ad['photo']:
                            await bot.send_photo(chat_id, ad['photo'], caption=text, parse_mode="Markdown")
                        else:
                            await bot.send_message(chat_id, text, parse_mode="Markdown")
                    except:
                        pass
                    
                    # Сохраняем как просмотренное
                    cursor.execute("INSERT INTO seen_ads (ad_id, query_id, seen_at) VALUES (?, ?, ?)",
                                   (ad['id'], q_id, datetime.now().isoformat()))
                    conn.commit()
        
        except Exception as e:
            logging.error(f"Фоновый процесс ошибка: {e}")
        
        await asyncio.sleep(random.randint(180, 420))  # 3-7 минут

# ========== ЗАПУСК ==========
async def main():
    asyncio.create_task(check_avito_loop())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
