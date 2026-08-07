import telebot
import sqlite3
import requests
from bs4 import BeautifulSoup
import time
import threading
from datetime import datetime
import os

TOKEN = os.getenv("TOKEN")  # Токен берется из переменных окружения Railway
bot = telebot.TeleBot(TOKEN)

# База данных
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

def parse_avito(link):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        response = requests.get(link, headers=headers, timeout=10)
        soup = BeautifulSoup(response.text, "html.parser")
        items = soup.find_all("div", class_="iva-item-content")
        result = []
        for item in items[:1]:  # Берем только первое объявление для теста
            title_tag = item.find("a", class_="iva-item-title")
            price_tag = item.find("span", class_="price-text")
            if title_tag and price_tag:
                title = title_tag.get_text(strip=True)
                price = price_tag.get_text(strip=True)
                link = "https://avito.ru" + title_tag.get("href", "")
                result.append({"title": title, "price": price, "link": link})
        return result
    except:
        return []

def check_all_links():
    while True:
        try:
            cursor.execute("SELECT chat_id, link FROM users WHERE is_active = 1")
            users = cursor.fetchall()
            for chat_id, link in users:
                items = parse_avito(link)
                if items:
                    item = items[0]
                    text = f"🔔 НОВОЕ ОБЪЯВЛЕНИЕ!\n\n📌 {item['title']}\n💰 {item['price']}\n🔗 {item['link']}"
                    try:
                        bot.send_message(chat_id, text)
                    except:
                        pass
                    cursor.execute("UPDATE users SET last_check = ? WHERE chat_id = ?", 
                                   (datetime.now().isoformat(), chat_id))
                    conn.commit()
        except:
            pass
        time.sleep(300)

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "Привет! Я AvitoHunterBot. Пришли ссылку на поиск Avito.")

@bot.message_handler(func=lambda message: True)
def save_link(message):
    if "avito.ru" in message.text.lower():
        chat_id = message.chat.id
        link = message.text
        cursor.execute("SELECT id FROM users WHERE chat_id = ? AND link = ?", (chat_id, link))
        if cursor.fetchone():
            bot.reply_to(message, "⚠️ Эта ссылка уже сохранена.")
            return
        cursor.execute("INSERT INTO users (chat_id, link, last_check) VALUES (?, ?, ?)", 
                       (chat_id, link, datetime.now().isoformat()))
        conn.commit()
        bot.reply_to(message, "✅ Ссылка сохранена! Начинаю отслеживать.")
    else:
        bot.reply_to(message, "Отправьте ссылку с Avito.ru")

if __name__ == "__main__":
    thread = threading.Thread(target=check_all_links, daemon=True)
    thread.start()
    print("🚀 Бот запущен на Railway!")
    bot.infinity_polling()
