import telebot
import sqlite3
import requests
from bs4 import BeautifulSoup
import time
import threading
from datetime import datetime
import random
import os

# ===== ТОКЕН БОТА =====
TOKEN = "8765592284:AAFBd9UL8ld_KxxpFdj20aZvu4u2CLO2Ogk"
bot = telebot.TeleBot(TOKEN)

# ===== БАЗА ДАННЫХ =====
conn = sqlite3.connect("avito_bot.db", check_same_thread=False)
cursor = conn.cursor()
cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    link TEXT,
    last_check TEXT,
    is_active INTEGER DEFAULT 1
)
""")
conn.commit()

# ===== СПИСОК USER-AGENT ДЛЯ МАСКИРОВКИ =====
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

# ===== ФУНКЦИЯ ПАРСИНГА С ЗАЩИТОЙ =====
def parse_avito(link):
    """Парсит Avito с защитой от блокировок"""
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.8,en-US;q=0.5,en;q=0.3",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Cache-Control": "max-age=0",
    }
    
    try:
        # Случайная задержка перед запросом (3-7 секунд)
        time.sleep(random.uniform(3, 7))
        
        response = requests.get(link, headers=headers, timeout=15)
        
        # Если Авито вернул капчу
        if "captcha" in response.text.lower():
            print("⚠️ Обнаружена капча! Пауза 5 минут...")
            time.sleep(300)
            return []
        
        soup = BeautifulSoup(response.text, "html.parser")
        
        # Ищем объявления (актуальные классы Avito)
        items = soup.find_all("div", class_="iva-item-content")
        result = []
        
        for item in items[:3]:  # Берём первые 3 объявления
            title_tag = item.find("a", class_="iva-item-title")
            price_tag = item.find("span", class_="price-text")
            link_tag = item.find("a", class_="iva-item-title")
            
            if title_tag and price_tag and link_tag:
                title = title_tag.get_text(strip=True)
                price = price_tag.get_text(strip=True)
                link = "https://avito.ru" + link_tag.get("href", "")
                
                result.append({
                    "title": title,
                    "price": price,
                    "link": link,
                    "time": datetime.now().strftime("%H:%M")
                })
        
        return result
        
    except requests.exceptions.Timeout:
        print("⏰ Таймаут запроса")
        return []
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        return []

# ===== ФОНОВЫЙ ПРОЦЕСС (ПРОВЕРКА КАЖДЫЕ 5-10 МИНУТ) =====
def check_all_links():
    while True:
        try:
            cursor.execute("SELECT chat_id, link FROM users WHERE is_active = 1")
            users = cursor.fetchall()
            
            for chat_id, link in users:
                items = parse_avito(link)
                
                if items:
                    for item in items:
                        text = f"""🔔 НОВОЕ ОБЪЯВЛЕНИЕ!

📌 {item['title']}
💰 {item['price']}
🕐 {item['time']}
🔗 {item['link']}"""
                        
                        try:
                            bot.send_message(chat_id, text)
                        except:
                            pass
                    
                    cursor.execute(
                        "UPDATE users SET last_check = ? WHERE chat_id = ?", 
                        (datetime.now().isoformat(), chat_id)
                    )
                    conn.commit()
                    
        except Exception as e:
            print(f"❌ Ошибка в фоне: {e}")
        
        # Случайный интервал от 5 до 10 минут
        wait_time = random.randint(300, 600)
        print(f"⏳ Следующая проверка через {wait_time//60} минут")
        time.sleep(wait_time)

# ===== ОБРАБОТЧИКИ КОМАНД =====
@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(
        message, 
        "Привет! Я AvitoHunterBot.\n\n"
        "Просто отправь мне ссылку на поиск Avito, и я буду отслеживать новые объявления.\n\n"
        "Пример ссылки:\n"
        "https://www.avito.ru/moskva?q=iphone+14"
    )

@bot.message_handler(func=lambda message: True)
def save_link(message):
    if "avito.ru" in message.text.lower():
        chat_id = message.chat.id
        link = message.text.strip()
        
        # Проверяем, есть ли уже такая ссылка
        cursor.execute(
            "SELECT id FROM users WHERE chat_id = ? AND link = ?", 
            (chat_id, link)
        )
        
        if cursor.fetchone():
            bot.reply_to(message, "⚠️ Эта ссылка уже сохранена.")
            return
        
        # Сохраняем в базу
        cursor.execute(
            "INSERT INTO users (chat_id, link, last_check) VALUES (?, ?, ?)", 
            (chat_id, link, datetime.now().isoformat())
        )
        conn.commit()
        
        bot.reply_to(message, "✅ Ссылка сохранена! Начинаю отслеживать.")
    else:
        bot.reply_to(message, "❌ Отправьте ссылку с Avito.ru")

# ===== ЗАПУСК =====
if __name__ == "__main__":
    # Запускаем фоновый процесс
    thread = threading.Thread(target=check_all_links, daemon=True)
    thread.start()
    
    print("🚀 Бот запущен!")
    print(f"📊 В базе {cursor.execute('SELECT COUNT(*) FROM users').fetchone()[0]} пользователей")
    
    bot.infinity_polling()
