# bot.py — ИСПРАВЛЕННАЯ ВЕРСИЯ
# Фиксы:
#   1. Зеркала: callback_data теперь использует числовой mirror_id (не токен)
#   2. Оплата: при нажатии «ОПЛАТИЛ» запрашивается скриншот чека
#   3. Скриншоты летят в логгер с кнопками выдать доступ / выдать баланс
#   4. log_to_admin поддерживает parse_mode HTML
#   5. Профиль / депозит — все callback_data < 64 байт

import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, InputMediaPhoto
import sqlite3
import time
import threading
import requests
import random
import string
from datetime import datetime
import os

# ========== КОНФИГ ==========
MAIN_BOT_TOKEN       = os.getenv('MAIN_BOT_TOKEN')
WORKER_BOT_TOKEN     = os.getenv('WORKER_BOT_TOKEN')
LOGGER_BOT_TOKEN     = os.getenv('LOGGER_BOT_TOKEN')
ADMIN_ID             = os.getenv('ADMIN_ID')
CRYPTOBOT_TOKEN      = os.getenv('CRYPTOBOT_TOKEN')
DONATIONALERTS_NICK  = os.getenv('DONATIONALERTS_NICK')

MAIN_CHANNEL     = "https://t.me/+S75wQGSxdBw2Mzhh"
REVIEWS_CHANNEL  = "https://t.me/+Bb17ibvo_yMzZTAx"
PAYMENT_CHANNEL  = "https://t.me/+tzeYwAOSIRZiNDRh"

PHOTO_5_10  = "AgACAgIAAxkBAAIB"
PHOTO_10_18 = "AgACAgIAAxkBAAIC"

PRICE_5_10  = 600
PRICE_10_18 = 450
USDT_RATE   = 100

CRYPTO_PAYMENT_600 = "https://t.me/send?start=IVMzuIHtBnQf"
CRYPTO_PAYMENT_450 = "https://t.me/send?start=IVP4orolsPew"

# ========== БАЗА ДАННЫХ ==========
conn = sqlite3.connect('bot.db', check_same_thread=False)
conn.row_factory = sqlite3.Row
c = conn.cursor()

c.executescript('''
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY, username TEXT,
    first_seen INTEGER, last_seen INTEGER,
    balance INTEGER DEFAULT 0, channel_msg_id INTEGER
);
CREATE TABLE IF NOT EXISTS mirrors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT UNIQUE, username TEXT,
    added_by TEXT, added_at INTEGER, is_active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS current_bot (
    id INTEGER PRIMARY KEY,
    token TEXT, username TEXT, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT, username TEXT, amount INTEGER,
    method TEXT, status TEXT, invoice_id TEXT, timestamp INTEGER
);
CREATE TABLE IF NOT EXISTS pending_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT, username TEXT, amount INTEGER,
    product TEXT, screenshot_file_id TEXT, timestamp INTEGER
);
CREATE TABLE IF NOT EXISTS user_sessions (
    user_id TEXT PRIMARY KEY, step TEXT, data TEXT
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    user_id TEXT PRIMARY KEY, step TEXT
);
CREATE TABLE IF NOT EXISTS user_stats (
    user_id TEXT PRIMARY KEY,
    ref_code TEXT, earned INTEGER DEFAULT 0, ref_clicks INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS referals (
    code TEXT PRIMARY KEY, owner_id TEXT,
    earnings INTEGER DEFAULT 0, clicks INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS promo_codes (
    code TEXT PRIMARY KEY, discount INTEGER,
    uses_left INTEGER, created_at INTEGER, is_active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS user_promo (
    user_id TEXT PRIMARY KEY, discount INTEGER, expires_at INTEGER
);
''')
conn.commit()

db_lock = threading.Lock()

# ========== УТИЛИТЫ БД ==========
def db(query, params=()):
    with db_lock:
        c.execute(query, params)
        conn.commit()
        return c

def dbf(query, params=()):
    with db_lock:
        c.execute(query, params)
        return c.fetchone()

def dbfa(query, params=()):
    with db_lock:
        c.execute(query, params)
        return c.fetchall()

# ========== ЛОГГЕР ==========
def log_to_admin(text, photo=None, reply_markup=None):
    """Отправить сообщение или фото в лог-бот."""
    try:
        if photo:
            payload = {
                "chat_id": ADMIN_ID,
                "photo": photo,
                "caption": text,
                "parse_mode": "HTML"
            }
            if reply_markup:
                import json as _json
                payload["reply_markup"] = _json.dumps(reply_markup)
            requests.post(
                f"https://api.telegram.org/bot{LOGGER_BOT_TOKEN}/sendPhoto",
                json=payload, timeout=10
            )
        else:
            payload = {
                "chat_id": ADMIN_ID,
                "text": text,
                "parse_mode": "HTML"
            }
            if reply_markup:
                import json as _json
                payload["reply_markup"] = _json.dumps(reply_markup)
            requests.post(
                f"https://api.telegram.org/bot{LOGGER_BOT_TOKEN}/sendMessage",
                json=payload, timeout=10
            )
    except Exception as e:
        print(f"[log_to_admin error] {e}")

# ========== ПОЛЬЗОВАТЕЛИ ==========
def register_user(user_id, username, ref_code=None):
    existing = dbf("SELECT 1 FROM users WHERE user_id=?", (user_id,))
    if not existing:
        db("INSERT INTO users (user_id, username, first_seen, last_seen, balance) VALUES (?,?,?,?,0)",
           (user_id, username, int(time.time()), int(time.time())))
        if ref_code and ref_code != user_id:
            db("UPDATE referals SET clicks=clicks+1 WHERE code=?", (ref_code,))
            db("INSERT OR IGNORE INTO user_stats (user_id, ref_code, earned, ref_clicks) VALUES (?,?,0,0)",
               (user_id, ref_code))
            log_to_admin(f"🔗 <b>новый реферал</b>\n👤 @{username} по коду {ref_code}")
    else:
        db("UPDATE users SET username=?, last_seen=? WHERE user_id=?",
           (username, int(time.time()), user_id))

def get_balance(user_id):
    row = dbf("SELECT balance FROM users WHERE user_id=?", (user_id,))
    return row[0] if row else 0

def update_balance(user_id, amount):
    db("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, user_id))

# ========== РЕФЕРАЛКА ==========
def generate_ref_code(user_id):
    code = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
    db("INSERT OR REPLACE INTO user_stats (user_id, ref_code, earned, ref_clicks) VALUES (?,?,0,0)", (user_id, code))
    db("INSERT OR IGNORE INTO referals (code, owner_id, earnings, clicks) VALUES (?,?,0,0)", (code, user_id))
    return code

def get_ref_link(user_id):
    row = dbf("SELECT ref_code FROM user_stats WHERE user_id=?", (user_id,))
    code = row[0] if (row and row[0]) else generate_ref_code(user_id)
    try:
        r = requests.get(f"https://api.telegram.org/bot{WORKER_BOT_TOKEN}/getMe", timeout=5)
        bot_username = r.json()['result']['username'] if r.ok else "bot"
    except:
        bot_username = "bot"
    return f"https://t.me/{bot_username}?start=ref_{user_id}"

# ========== ПРОМОКОДЫ ==========
def create_promo_code(code, discount, uses):
    db("INSERT OR REPLACE INTO promo_codes VALUES (?,?,?,?,1)", (code.upper(), discount, uses, int(time.time())))

def get_all_promos():
    return dbfa("SELECT code, discount, uses_left FROM promo_codes WHERE is_active=1 AND uses_left>0")

def apply_promo(user_id, code):
    row = dbf("SELECT discount, uses_left FROM promo_codes WHERE code=? AND is_active=1 AND uses_left>0", (code.upper(),))
    if not row:
        return False, 0
    discount = row[0]
    db("INSERT OR REPLACE INTO user_promo (user_id, discount, expires_at) VALUES (?,?,?)",
       (user_id, discount, int(time.time()) + 3600))
    db("UPDATE promo_codes SET uses_left=uses_left-1 WHERE code=?", (code.upper(),))
    return True, discount

def get_user_discount(user_id):
    row = dbf("SELECT discount FROM user_promo WHERE user_id=? AND expires_at>?", (user_id, int(time.time())))
    return row[0] if row else 0

# ========== КАЗИНО ==========
def play_mines(bet):
    if random.random() < 0.45:
        win = int(bet * random.choice([1.5, 2.0, 2.5]))
        return win, f"🎉 выигрыш: {win}₽!"
    return 0, "💥 мина взорвалась"

def play_rocket(bet):
    if random.random() < 0.45:
        mult = random.choice([1.5, 2.0, 2.5, 3.0])
        win = int(bet * mult)
        return win, f"🚀 x{mult} → +{win}₽"
    return 0, "💥 ракета взорвалась"

def open_case(bet):
    items = [
        {"name": "обычный скин",    "mult": 0.5, "chance": 40},
        {"name": "редкий скин",     "mult": 1.5, "chance": 30},
        {"name": "эпический скин",  "mult": 3.0, "chance": 20},
        {"name": "легендарный скин","mult": 5.0, "chance": 10},
    ]
    rnd, cumulative = random.randint(1, 100), 0
    for item in items:
        cumulative += item["chance"]
        if rnd <= cumulative:
            win = int(bet * item["mult"])
            return win, f"📦 {item['name']} → +{win}₽"
    return 0, "ничего не выпало"

# ========== ЗЕРКАЛА ==========
# ВАЖНО: никогда не суём токен в callback_data (>64 байт = глюки)
# Используем числовой id из таблицы mirrors

def get_current_bot():
    row = dbf("SELECT token, username FROM current_bot WHERE id=1")
    if row:
        return row[0], row[1]
    set_current_bot(WORKER_BOT_TOKEN, "worker_bot")
    return WORKER_BOT_TOKEN, "worker_bot"

def set_current_bot(token, username):
    db("DELETE FROM current_bot WHERE id=1")
    db("INSERT INTO current_bot (id, token, username, updated_at) VALUES (1,?,?,?)",
       (token, username, int(time.time())))
    log_to_admin(f"🔄 текущий бот: @{username}")

def check_bot_alive(token):
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=5)
        if r.json().get('ok'):
            return True, r.json()['result']['username']
        return False, None
    except:
        return False, None

def add_mirror(token, username, added_by):
    db("INSERT OR REPLACE INTO mirrors (token, username, added_by, added_at, is_active) VALUES (?,?,?,?,1)",
       (token, username, added_by, int(time.time())))
    log_to_admin(f"➕ <b>новое зеркало</b>\n🤖 @{username}\n👤 добавил: {added_by}")

def delete_mirror(mirror_id):
    db("UPDATE mirrors SET is_active=0 WHERE id=?", (mirror_id,))

def get_all_mirrors():
    # Возвращает (id, token, username)
    return dbfa("SELECT id, token, username FROM mirrors WHERE is_active=1 ORDER BY added_at DESC")

def get_mirror_by_id(mirror_id):
    return dbf("SELECT id, token, username FROM mirrors WHERE id=? AND is_active=1", (mirror_id,))

def rotate_bot():
    current_token, current_name = get_current_bot()
    alive, _ = check_bot_alive(current_token)
    if not alive:
        log_to_admin(f"💀 бот @{current_name} умер!")
        for mid, token, username in get_all_mirrors():
            if token == current_token:
                continue
            alive, _ = check_bot_alive(token)
            if alive:
                set_current_bot(token, username)
                log_to_admin(f"🔄 авто-ротация → @{username}")
                return True
        set_current_bot(WORKER_BOT_TOKEN, "worker_bot_default")
        log_to_admin("❌ нет живых зеркал, переключился на резервного")
    return True

def monitor_bots():
    while True:
        try:
            rotate_bot()
        except:
            pass
        time.sleep(600)

# ========== ЗАКРЕПЛЁННОЕ СООБЩЕНИЕ ==========
def send_pinned_message(chat_id, user_id):
    row = dbf("SELECT channel_msg_id FROM users WHERE user_id=?", (user_id,))
    if row and row[0]:
        return
    text = ("📢 <b>подпишись на наш канал</b>\n\n"
            "в канале мы публикуем:\n▪️ промокоды на скидку\n"
            "▪️ анонсы новых товаров\n▪️ розыгрыши")
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📢 подписаться", url=MAIN_CHANNEL))
    try:
        sent = worker_bot.send_message(chat_id, text, parse_mode='HTML', reply_markup=kb)
        worker_bot.pin_chat_message(chat_id, sent.message_id)
        db("UPDATE users SET channel_msg_id=? WHERE user_id=?", (sent.message_id, user_id))
    except:
        pass

# ========== ГЛАВНОЕ МЕНЮ ==========
def main_menu():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("🛒 магазин",       callback_data="shop"),
        InlineKeyboardButton("🎰 казино",         callback_data="casino"),
        InlineKeyboardButton("⭐ отзывы",         callback_data="reviews"),
        InlineKeyboardButton("📈 рефералка",      callback_data="referral"),
        InlineKeyboardButton("🎟 промокод",       callback_data="promo"),
        InlineKeyboardButton("👤 профиль",        callback_data="profile"),
        InlineKeyboardButton("🎬 пробное видео",  callback_data="trial_video"),
    )
    return kb

# ========== ИНЛАЙН КЛАВИШИ ДЛЯ ОПЛАТЫ ==========
def _pay_kb(back_cb, paid_cb, pay_url):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("💳 ОПЛАТИТЬ", url=pay_url),
        InlineKeyboardButton("✅ ОПЛАТИЛ — отправить скриншот", callback_data=paid_cb),
        InlineKeyboardButton("🔙 назад", callback_data=back_cb),
    )
    return kb

# ========== ОСНОВНОЙ БОТ (переходник) ==========
main_bot = telebot.TeleBot(MAIN_BOT_TOKEN)

@main_bot.message_handler(commands=['start'])
def main_start(m):
    user_id  = str(m.from_user.id)
    username = m.from_user.username or "no_username"
    register_user(user_id, username)
    current_token, current_name = get_current_bot()
    alive, real_name = check_bot_alive(current_token)
    if not alive:
        rotate_bot()
        current_token, current_name = get_current_bot()
        alive, real_name = check_bot_alive(current_token)
    if alive and real_name:
        current_name = real_name
    main_bot.reply_to(m, f"🤖 актуальный бот\n\n@{current_name}\n\n👇 нажми на username выше")

# ========== БОТ-ПРОДАЖ ==========
worker_bot = telebot.TeleBot(WORKER_BOT_TOKEN)

@worker_bot.message_handler(commands=['start'])
def worker_start(m):
    user_id  = str(m.from_user.id)
    username = m.from_user.username or "no_username"
    ref_code = None
    if len(m.text.split()) > 1 and m.text.split()[1].startswith('ref_'):
        ref_code = m.text.split()[1].replace('ref_', '')
        row = dbf("SELECT owner_id FROM referals WHERE code=?", (ref_code,))
        if row:
            log_to_admin(f"🔗 <b>новый реферал</b>\n👤 @{username} → от {row[0]}")
    register_user(user_id, username, ref_code)
    send_pinned_message(m.chat.id, user_id)
    worker_bot.send_message(
        m.chat.id,
        "🍼 <b>детское питание shop</b>\n\nвыбери действие:",
        parse_mode='HTML', reply_markup=main_menu()
    )

@worker_bot.callback_query_handler(func=lambda call: True)
def worker_cb(call):
    user_id  = str(call.from_user.id)
    username = call.from_user.username or "no_username"
    cid      = call.message.chat.id
    mid      = call.message.message_id

    # ── Магазин ──────────────────────────────────
    if call.data == "shop":
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("👶 5-10 лет — 600₽",  callback_data="buy_5_10"),
            InlineKeyboardButton("🧒 10-18 лет — 450₽", callback_data="buy_10_18"),
            InlineKeyboardButton("🔙 назад",             callback_data="back"),
        )
        worker_bot.edit_message_text(
            "📦 <b>выбери категорию:</b>",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data == "buy_5_10":
        discount = get_user_discount(user_id)
        price    = int(PRICE_5_10 * (100 - discount) / 100) if discount else PRICE_5_10
        disc_str = f"\n✨ скидка {discount}%!" if discount else ""
        caption  = (f"👶 <b>5-10 лет</b>{disc_str}\n\n"
                    f"💰 цена: {price}₽\n\n"
                    f"💳 оплати и нажми «ОПЛАТИЛ»\n"
                    f"📺 инструкция: https://youtu.be/l5qt_5l0DfI\n\n"
                    f"⚠️ в комментарии к переводу укажи: @{username}")
        kb = _pay_kb("shop", f"askscr_{price}_510", CRYPTO_PAYMENT_600)
        try:
            worker_bot.edit_message_media(
                InputMediaPhoto(PHOTO_5_10, caption=caption, parse_mode='HTML'),
                cid, mid, reply_markup=kb
            )
        except:
            worker_bot.edit_message_text(caption, cid, mid, parse_mode='HTML', reply_markup=kb)

    elif call.data == "buy_10_18":
        discount = get_user_discount(user_id)
        price    = int(PRICE_10_18 * (100 - discount) / 100) if discount else PRICE_10_18
        disc_str = f"\n✨ скидка {discount}%!" if discount else ""
        caption  = (f"🧒 <b>10-18 лет</b>{disc_str}\n\n"
                    f"💰 цена: {price}₽\n\n"
                    f"💳 оплати и нажми «ОПЛАТИЛ»\n"
                    f"📺 инструкция: https://youtu.be/l5qt_5l0DfI\n\n"
                    f"⚠️ в комментарии к переводу укажи: @{username}")
        kb = _pay_kb("shop", f"askscr_{price}_1018", CRYPTO_PAYMENT_450)
        try:
            worker_bot.edit_message_media(
                InputMediaPhoto(PHOTO_10_18, caption=caption, parse_mode='HTML'),
                cid, mid, reply_markup=kb
            )
        except:
            worker_bot.edit_message_text(caption, cid, mid, parse_mode='HTML', reply_markup=kb)

    # ── Запрос скриншота для товара ──────────────
    elif call.data.startswith("askscr_"):
        # askscr_{price}_{product_code}
        parts   = call.data.split("_")
        price   = parts[1]
        product = parts[2]   # 510 или 1018
        db("INSERT OR REPLACE INTO user_sessions VALUES (?,?,?)",
           (user_id, "awaiting_screenshot", f"{price}_{product}"))
        worker_bot.answer_callback_query(call.id)
        worker_bot.send_message(
            cid,
            "📸 <b>Отправь скриншот чека об оплате</b>\n\n"
            "После проверки админ вышлет доступ.",
            parse_mode='HTML'
        )

    # ── Отзывы ───────────────────────────────────
    elif call.data == "reviews":
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("⭐ канал с отзывами", url=REVIEWS_CHANNEL),
            InlineKeyboardButton("🔙 назад", callback_data="back"),
        )
        worker_bot.edit_message_text("⭐ отзывы наших клиентов", cid, mid, reply_markup=kb)

    # ── Рефералка ─────────────────────────────────
    elif call.data == "referral":
        ref_link = get_ref_link(user_id)
        row      = dbf("SELECT earned, ref_clicks FROM user_stats WHERE user_id=?", (user_id,))
        earned   = row[0] if row else 0
        clicks   = row[1] if row else 0
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton("🔙 назад", callback_data="back"))
        worker_bot.edit_message_text(
            f"📈 <b>рефералка</b>\n\n"
            f"твоя ссылка:\n<code>{ref_link}</code>\n\n"
            f"💰 заработано: {earned}₽\n"
            f"👥 переходов: {clicks}\n"
            f"🎁 40% с пополнений рефералов",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    # ── Промокод ──────────────────────────────────
    elif call.data == "promo":
        db("INSERT OR REPLACE INTO user_sessions VALUES (?,?,?)", (user_id, "awaiting_promo", ""))
        worker_bot.answer_callback_query(call.id)
        worker_bot.delete_message(cid, mid)
        worker_bot.send_message(cid, "🎟 введи промокод:")

    # ── Профиль ───────────────────────────────────
    elif call.data == "profile":
        balance = get_balance(user_id)
        row     = dbf("SELECT earned FROM user_stats WHERE user_id=?", (user_id,))
        earned  = row[0] if row else 0
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("💰 пополнить баланс", callback_data="deposit"),
            InlineKeyboardButton("🔙 назад",            callback_data="back"),
        )
        worker_bot.edit_message_text(
            f"👤 <b>профиль</b>\n\n"
            f"🆔 id: {user_id}\n"
            f"👤 username: @{username}\n"
            f"💰 баланс казино: {balance}₽\n"
            f"💸 заработано рефералами: {earned}₽",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    # ── Пополнить баланс ──────────────────────────
    elif call.data == "deposit":
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("💎 CRYPTOBOT (USDT)",           callback_data="dep_crypto"),
            InlineKeyboardButton("💳 DONATIONALERTS (карта РФ)",   callback_data="dep_da"),
            InlineKeyboardButton("🔙 назад",                        callback_data="profile"),
        )
        worker_bot.edit_message_text(
            "💰 <b>пополнить баланс казино</b>\n\nвыбери способ:",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data == "dep_crypto":
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("10$ (~1000₽)",  callback_data="dc_10"),
            InlineKeyboardButton("20$ (~2000₽)",  callback_data="dc_20"),
            InlineKeyboardButton("50$ (~5000₽)",  callback_data="dc_50"),
            InlineKeyboardButton("✏️ СВОЯ СУММА", callback_data="dc_custom"),
            InlineKeyboardButton("🔙 назад",       callback_data="deposit"),
        )
        worker_bot.edit_message_text(
            "💰 <b>пополнение через CRYPTOBOT</b>\n\nвыбери сумму:",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data.startswith("dc_"):
        val = call.data[3:]
        if val == "custom":
            db("INSERT OR REPLACE INTO user_sessions VALUES (?,?,?)", (user_id, "awaiting_custom_dep", ""))
            worker_bot.answer_callback_query(call.id)
            worker_bot.delete_message(cid, mid)
            worker_bot.send_message(cid, "✏️ введи сумму в рублях (минимум 100₽):")
            return
        usdt = int(val)
        rub  = usdt * USDT_RATE
        text = (f"💰 <b>пополнение через CRYPTOBOT</b>\n\n"
                f"💰 сумма: {rub}₽ ({usdt} USDT)\n\n"
                f"⚠️ в комментарии укажи: @{username}")
        kb = _pay_kb("dep_crypto", f"askdepscr_{rub}", CRYPTO_PAYMENT_600)
        worker_bot.edit_message_text(text, cid, mid, parse_mode='HTML', reply_markup=kb)

    elif call.data == "dep_da":
        text = (f"💰 <b>пополнение через DONATIONALERTS</b>\n\n"
                f"1️⃣ перейди по ссылке\n"
                f"2️⃣ укажи сумму (от 100₽)\n"
                f"3️⃣ оплати картой\n"
                f"4️⃣ отправь скриншот чека сюда\n\n"
                f"⚠️ в комментарии укажи: @{username}\n\n"
                f"🔗 https://www.donationalerts.com/r/{DONATIONALERTS_NICK}")
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("💳 ПЕРЕЙТИ К ОПЛАТЕ",
                                 url=f"https://www.donationalerts.com/r/{DONATIONALERTS_NICK}"),
            InlineKeyboardButton("📸 ОТПРАВИТЬ СКРИНШОТ", callback_data="askdepscr_0_da"),
            InlineKeyboardButton("🔙 назад", callback_data="deposit"),
        )
        worker_bot.edit_message_text(text, cid, mid, parse_mode='HTML', reply_markup=kb)

    # Запрос скриншота для пополнения баланса
    elif call.data.startswith("askdepscr_"):
        # askdepscr_{rub}  или  askdepscr_0_da
        parts = call.data.split("_")
        rub   = parts[1]
        src   = parts[2] if len(parts) > 2 else "crypto"
        db("INSERT OR REPLACE INTO user_sessions VALUES (?,?,?)",
           (user_id, "awaiting_dep_screenshot", f"{rub}_{src}"))
        worker_bot.answer_callback_query(call.id)
        worker_bot.send_message(
            cid,
            "📸 <b>Отправь скриншот чека</b>\n\n"
            "После проверки баланс будет зачислен.",
            parse_mode='HTML'
        )

    # ── Пробное видео / зеркало ───────────────────
    elif call.data == "trial_video":
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("🤖 создать бота", url="https://t.me/botfather"),
            InlineKeyboardButton("📤 отправить токен", callback_data="send_trial_token"),
            InlineKeyboardButton("🔙 назад", callback_data="back"),
        )
        worker_bot.edit_message_text(
            "🎬 <b>пробное видео</b>\n\n"
            "за создание бота получишь 3 пробных видео!\n\n"
            "1️⃣ создай бота в @botfather\n"
            "2️⃣ отправь токен сюда\n"
            "3️⃣ получи доступ к 3 видео\n\n"
            "🤝 бот попадёт в нашу базу зеркал",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data == "send_trial_token":
        db("INSERT OR REPLACE INTO user_sessions VALUES (?,?,?)", (user_id, "awaiting_mirror", ""))
        worker_bot.answer_callback_query(call.id)
        worker_bot.delete_message(cid, mid)
        worker_bot.send_message(cid, "📝 отправь токен бота:\n`1234567890:ABCDEFGHIJKLxxx`", parse_mode='Markdown')

    # ── Казино ────────────────────────────────────
    elif call.data == "casino":
        balance = get_balance(user_id)
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("💣 mine",    callback_data="g_mines"),
            InlineKeyboardButton("🚀 rocket",  callback_data="g_rocket"),
            InlineKeyboardButton("📦 кейсы",   callback_data="g_case"),
            InlineKeyboardButton("🔙 назад",   callback_data="back"),
        )
        worker_bot.edit_message_text(
            f"🎰 <b>казино</b>\n\n💰 баланс: {balance}₽\n\nвыбери игру:",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data.startswith("g_"):
        game    = call.data[2:]
        balance = get_balance(user_id)
        if balance < 10:
            worker_bot.answer_callback_query(call.id, "❌ пополни баланс в профиле", show_alert=True)
            return
        kb = InlineKeyboardMarkup(row_width=3)
        kb.add(
            InlineKeyboardButton("10₽",      callback_data=f"p_{game}_10"),
            InlineKeyboardButton("50₽",      callback_data=f"p_{game}_50"),
            InlineKeyboardButton("100₽",     callback_data=f"p_{game}_100"),
            InlineKeyboardButton("🔙 назад", callback_data="casino"),
        )
        worker_bot.edit_message_text(
            f"🎲 <b>{game.upper()}</b>\n💰 баланс: {balance}₽\n\nвыбери ставку:",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data.startswith("p_"):
        parts = call.data.split("_")
        game  = parts[1]
        bet   = int(parts[2])
        balance = get_balance(user_id)
        if balance < bet:
            worker_bot.answer_callback_query(call.id, "❌ недостаточно средств!", show_alert=True)
            return
        update_balance(user_id, -bet)
        if game == "mines":
            win, msg = play_mines(bet)
        elif game == "rocket":
            win, msg = play_rocket(bet)
        else:
            win, msg = open_case(bet)
        if win > 0:
            update_balance(user_id, win)
        new_bal = get_balance(user_id)
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("🔄 сыграть ещё", callback_data=f"g_{game}"),
            InlineKeyboardButton("🔙 в казино",     callback_data="casino"),
        )
        worker_bot.edit_message_text(
            f"🎮 <b>{game.upper()}</b> | ставка: {bet}₽\n\n{msg}\n\n💰 баланс: {new_bal}₽",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif call.data == "back":
        worker_bot.edit_message_text(
            "🍼 <b>детское питание shop</b>\n\nвыбери действие:",
            cid, mid, parse_mode='HTML', reply_markup=main_menu()
        )

# ========== ТЕКСТОВЫЕ СООБЩЕНИЯ (worker) ==========
@worker_bot.message_handler(func=lambda m: True, content_types=['text', 'photo'])
def worker_text(m):
    user_id  = str(m.from_user.id)
    username = m.from_user.username or "no_username"
    row      = dbf("SELECT step, data FROM user_sessions WHERE user_id=?", (user_id,))
    step     = row[0] if row else None
    sdata    = row[1] if row else ""

    # ── Промокод ─────────────────────────────────
    if step == "awaiting_promo":
        code = m.text.strip().upper()
        ok, disc = apply_promo(user_id, code)
        worker_bot.reply_to(m, f"✅ промокод {code} активирован! скидка {disc}%" if ok else "❌ неверный промокод")
        db("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    # ── Зеркало ───────────────────────────────────
    elif step == "awaiting_mirror":
        token = m.text.strip()
        if ':' not in token:
            worker_bot.reply_to(m, "❌ неверный формат токена")
            return
        alive, bot_username = check_bot_alive(token)
        if not alive:
            worker_bot.reply_to(m, "❌ бот не существует или заблокирован")
            return
        add_mirror(token, bot_username, username)
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton("🎬 ПОЛУЧИТЬ 3 ВИДЕО", url="https://t.me/+fEQI916fF2ZkNDMx"))
        worker_bot.reply_to(m, f"✅ бот @{bot_username} добавлен в зеркала! 🤝\n\n🎁 вот твои 3 пробных видео:", reply_markup=kb)
        db("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    # ── Своя сумма пополнения ─────────────────────
    elif step == "awaiting_custom_dep":
        try:
            rub = int(m.text.strip())
            if rub < 100:
                worker_bot.reply_to(m, "❌ минимум 100₽")
                return
            usdt = max(1, rub // USDT_RATE)
            text = (f"💰 <b>пополнение через CRYPTOBOT</b>\n\n"
                    f"💰 сумма: {rub}₽ ({usdt} USDT)\n\n"
                    f"⚠️ в комментарии укажи: @{username}")
            kb = _pay_kb("dep_crypto", f"askdepscr_{rub}", CRYPTO_PAYMENT_600)
            worker_bot.send_message(m.chat.id, text, parse_mode='HTML', reply_markup=kb)
            db("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
        except:
            worker_bot.reply_to(m, "❌ введи число")

    # ── Скриншот товара ───────────────────────────
    elif step == "awaiting_screenshot":
        if m.content_type != 'photo':
            worker_bot.reply_to(m, "❌ отправь именно фото чека")
            return
        # sdata = "{price}_{product}"
        parts   = sdata.split("_")
        price   = parts[0]
        product = parts[1] if len(parts) > 1 else "?"
        photo   = m.photo[-1].file_id

        # Сохраняем в pending
        db("INSERT INTO pending_payments (user_id, username, amount, product, screenshot_file_id, timestamp) VALUES (?,?,?,?,?,?)",
           (user_id, username, price, product, photo, int(time.time())))
        row_id = dbf("SELECT last_insert_rowid()")
        pid = row_id[0] if row_id else 0

        # Лог в админку с фото
        prod_label = "5-10 лет" if product == "510" else "10-18 лет"
        caption = (f"🛒 <b>НОВАЯ ОПЛАТА ТОВАРА</b>\n\n"
                   f"👤 @{username}\n"
                   f"🆔 {user_id}\n"
                   f"📦 {prod_label}\n"
                   f"💰 {price}₽\n"
                   f"⏰ {datetime.now().strftime('%H:%M %d.%m.%Y')}")
        # inline кнопка "выдать доступ" прямо под фото
        admin_kb_inline = {
            "inline_keyboard": [[
                {"text": "🎁 ВЫДАТЬ ДОСТУП", "callback_data": f"ga_{pid}"}
            ]]
        }
        log_to_admin(caption, photo=photo, reply_markup=admin_kb_inline)

        worker_bot.reply_to(m, "✅ скриншот отправлен! Ожидай подтверждения.")
        db("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    # ── Скриншот пополнения баланса ───────────────
    elif step == "awaiting_dep_screenshot":
        if m.content_type != 'photo':
            worker_bot.reply_to(m, "❌ отправь именно фото чека")
            return
        parts  = sdata.split("_")
        rub    = parts[0]
        src    = parts[1] if len(parts) > 1 else "?"
        photo  = m.photo[-1].file_id

        db("INSERT INTO pending_payments (user_id, username, amount, product, screenshot_file_id, timestamp) VALUES (?,?,?,?,?,?)",
           (user_id, username, rub, "deposit", photo, int(time.time())))
        row_id = dbf("SELECT last_insert_rowid()")
        pid = row_id[0] if row_id else 0

        src_label = "DonationAlerts" if src == "da" else "CryptoBot"
        caption = (f"💳 <b>ПОПОЛНЕНИЕ БАЛАНСА</b>\n\n"
                   f"👤 @{username}\n"
                   f"🆔 {user_id}\n"
                   f"💰 {rub}₽\n"
                   f"🏦 {src_label}\n"
                   f"⏰ {datetime.now().strftime('%H:%M %d.%m.%Y')}")
        admin_kb_inline = {
            "inline_keyboard": [[
                {"text": "💰 ВЫДАТЬ БАЛАНС", "callback_data": f"gb_{pid}"}
            ]]
        }
        log_to_admin(caption, photo=photo, reply_markup=admin_kb_inline)

        worker_bot.reply_to(m, "✅ скриншот отправлен! Ожидай зачисления.")
        db("DELETE FROM user_sessions WHERE user_id=?", (user_id,))

    # Любое фото без сессии — тоже логируем
    elif m.content_type == 'photo':
        photo   = m.photo[-1].file_id
        caption = (f"📸 <b>скриншот без сессии</b>\n\n"
                   f"👤 @{username}\n🆔 {user_id}")
        log_to_admin(caption, photo=photo)
        worker_bot.reply_to(m, "✅ скриншот получен, передан админу.")

# ========== БОТ-ЛОГГЕР ==========
logger_bot = telebot.TeleBot(LOGGER_BOT_TOKEN)

def admin_kb():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("📊 статистика",     callback_data="a_stats"),
        InlineKeyboardButton("🪞 зеркала",         callback_data="a_mirrors"),
        InlineKeyboardButton("⏳ ожидают оплаты", callback_data="a_pending"),
        InlineKeyboardButton("📢 рассылка",        callback_data="a_spam"),
        InlineKeyboardButton("🎟 промокоды",       callback_data="a_promos"),
    )
    return kb

@logger_bot.message_handler(commands=['start', 'admin'])
def logger_start(m):
    if str(m.from_user.id) != ADMIN_ID:
        logger_bot.reply_to(m, "❌ доступ запрещён")
        return
    logger_bot.send_message(m.chat.id, "🔐 <b>админ панель</b>", parse_mode='HTML', reply_markup=admin_kb())

@logger_bot.callback_query_handler(func=lambda call: True)
def admin_cb(call):
    if str(call.from_user.id) != ADMIN_ID:
        logger_bot.answer_callback_query(call.id, "доступ запрещён")
        return

    cid = call.message.chat.id
    mid = call.message.message_id
    act = call.data

    # ── Статистика ───────────────────────────────
    if act == "a_stats":
        users   = dbf("SELECT COUNT(*) FROM users")[0]
        mirrors = dbf("SELECT COUNT(*) FROM mirrors WHERE is_active=1")[0]
        pending = dbf("SELECT COUNT(*) FROM pending_payments")[0]
        _, cur  = get_current_bot()
        text = (f"📊 <b>статистика</b>\n\n"
                f"👥 пользователей: {users}\n"
                f"🪞 зеркал: {mirrors}\n"
                f"⏳ ожидают оплаты: {pending}\n"
                f"🤖 текущий бот: @{cur}")
        logger_bot.edit_message_text(text, cid, mid, parse_mode='HTML', reply_markup=admin_kb())

    # ── Зеркала — список ─────────────────────────
    elif act == "a_mirrors":
        mirrors = get_all_mirrors()   # (id, token, username)
        if not mirrors:
            logger_bot.edit_message_text(
                "🪞 <b>зеркала</b>\n\nнет зеркал",
                cid, mid, parse_mode='HTML', reply_markup=admin_kb()
            )
            return
        current_token, _ = get_current_bot()
        kb = InlineKeyboardMarkup(row_width=1)
        for m_id, m_token, m_uname in mirrors:
            alive, _ = check_bot_alive(m_token)
            status   = "✅" if alive else "❌"
            is_cur   = " 🔵" if m_token == current_token else ""
            # callback_data: "mir_{id}" — короткий, токен НЕ используем
            kb.add(InlineKeyboardButton(
                f"{status} @{m_uname}{is_cur}",
                callback_data=f"mir_{m_id}"
            ))
        kb.add(InlineKeyboardButton("🔙 назад", callback_data="a_stats"))
        logger_bot.edit_message_text("🪞 <b>выбери зеркало</b>", cid, mid, parse_mode='HTML', reply_markup=kb)

    # ── Зеркало — действия ────────────────────────
    elif act.startswith("mir_"):
        m_id = int(act.split("_")[1])
        row  = get_mirror_by_id(m_id)
        if not row:
            logger_bot.answer_callback_query(call.id, "зеркало не найдено", show_alert=True)
            return
        _, m_token, m_uname = row
        current_token, _   = get_current_bot()
        alive, _           = check_bot_alive(m_token)
        status_str = "✅ живой" if alive else "❌ мёртвый"
        is_cur_str = "\n🔵 это текущий бот" if m_token == current_token else ""
        kb = InlineKeyboardMarkup(row_width=1)
        if m_token != current_token:
            kb.add(InlineKeyboardButton("🔄 СДЕЛАТЬ ТЕКУЩИМ", callback_data=f"setmir_{m_id}"))
        kb.add(InlineKeyboardButton("❌ УДАЛИТЬ",  callback_data=f"delmir_{m_id}"))
        kb.add(InlineKeyboardButton("🔙 НАЗАД",   callback_data="a_mirrors"))
        logger_bot.edit_message_text(
            f"🪞 <b>@{m_uname}</b>\n\nстатус: {status_str}{is_cur_str}",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif act.startswith("setmir_"):
        m_id = int(act.split("_")[1])
        row  = get_mirror_by_id(m_id)
        if not row:
            logger_bot.answer_callback_query(call.id, "зеркало не найдено", show_alert=True)
            return
        _, m_token, m_uname = row
        alive, real_uname   = check_bot_alive(m_token)
        if not alive:
            logger_bot.answer_callback_query(call.id, "❌ бот мёртв, нельзя сделать текущим", show_alert=True)
            return
        set_current_bot(m_token, real_uname or m_uname)
        logger_bot.answer_callback_query(call.id, f"✅ теперь текущий: @{m_uname}")
        logger_bot.edit_message_text(
            f"✅ текущий бот: @{m_uname}",
            cid, mid, reply_markup=admin_kb()
        )

    elif act.startswith("delmir_"):
        m_id = int(act.split("_")[1])
        delete_mirror(m_id)
        logger_bot.answer_callback_query(call.id, "✅ зеркало удалено")
        mirrors = get_all_mirrors()
        text = "✅ зеркало удалено\n\nнет зеркал" if not mirrors else "✅ зеркало удалено"
        logger_bot.edit_message_text(text, cid, mid, reply_markup=admin_kb())

    # ── Ожидающие оплаты ─────────────────────────
    elif act == "a_pending":
        rows = dbfa("SELECT id, user_id, username, amount, product, timestamp FROM pending_payments ORDER BY timestamp DESC")
        if not rows:
            logger_bot.edit_message_text("⏳ нет ожидающих оплат", cid, mid, reply_markup=admin_kb())
            return
        kb = InlineKeyboardMarkup(row_width=1)
        for row in rows:
            pid, uid, uname, amt, prod, ts = row
            dt  = datetime.fromtimestamp(ts).strftime("%H:%M %d.%m")
            lbl = "5-10л" if prod == "510" else ("10-18л" if prod == "1018" else prod)
            kb.add(InlineKeyboardButton(
                f"[{dt}] @{uname} — {amt}₽ ({lbl})",
                callback_data=f"pend_{pid}"
            ))
        kb.add(InlineKeyboardButton("🔙 назад", callback_data="a_stats"))
        logger_bot.edit_message_text(
            "⏳ <b>ожидают подтверждения:</b>",
            cid, mid, parse_mode='HTML', reply_markup=kb
        )

    elif act.startswith("pend_"):
        pid = int(act.split("_")[1])
        row = dbf("SELECT id, user_id, username, amount, product, screenshot_file_id FROM pending_payments WHERE id=?", (pid,))
        if not row:
            logger_bot.answer_callback_query(call.id, "не найдено", show_alert=True)
            return
        _, uid, uname, amt, prod, scr = row
        lbl = "5-10 лет" if prod == "510" else ("10-18 лет" if prod == "1018" else prod)
        kb  = InlineKeyboardMarkup(row_width=1)
        if prod == "deposit":
            kb.add(InlineKeyboardButton("💰 ВЫДАТЬ БАЛАНС",  callback_data=f"gb_{pid}"))
        else:
            kb.add(InlineKeyboardButton("🎁 ВЫДАТЬ ДОСТУП",  callback_data=f"ga_{pid}"))
        kb.add(InlineKeyboardButton("🔙 назад", callback_data="a_pending"))

        text = (f"⏳ <b>оплата #{pid}</b>\n\n"
                f"👤 @{uname} ({uid})\n"
                f"📦 {lbl}\n"
                f"💰 {amt}₽")
        if scr:
            try:
                logger_bot.send_photo(cid, scr, caption=text, parse_mode='HTML', reply_markup=kb)
                logger_bot.delete_message(cid, mid)
                return
            except:
                pass
        logger_bot.edit_message_text(text, cid, mid, parse_mode='HTML', reply_markup=kb)

    # ── Выдать доступ к товару ────────────────────
    elif act.startswith("ga_"):
        pid = int(act.split("_")[1])
        row = dbf("SELECT user_id, product FROM pending_payments WHERE id=?", (pid,))
        if not row:
            logger_bot.answer_callback_query(call.id, "не найдено", show_alert=True)
            return
        uid, prod = row
        db("DELETE FROM pending_payments WHERE id=?", (pid,))
        kb_user = InlineKeyboardMarkup()
        kb_user.add(InlineKeyboardButton("🍼 ПОЛУЧИТЬ ДОСТУП", url=PAYMENT_CHANNEL))
        try:
            worker_bot.send_message(uid, "✅ Оплата подтверждена! Нажми кнопку:", reply_markup=kb_user)
            logger_bot.answer_callback_query(call.id, "✅ доступ выдан")
            logger_bot.edit_message_reply_markup(cid, mid, reply_markup=None)
            logger_bot.send_message(cid, f"✅ доступ выдан пользователю {uid}", reply_markup=admin_kb())
        except:
            logger_bot.answer_callback_query(call.id, "❌ не удалось отправить")

    # ── Выдать баланс ─────────────────────────────
    elif act.startswith("gb_"):
        pid = int(act.split("_")[1])
        row = dbf("SELECT user_id, amount FROM pending_payments WHERE id=?", (pid,))
        if not row:
            logger_bot.answer_callback_query(call.id, "не найдено", show_alert=True)
            return
        uid, amt = row
        db("DELETE FROM pending_payments WHERE id=?", (pid,))
        update_balance(uid, int(amt))
        try:
            worker_bot.send_message(uid, f"✅ Баланс пополнен на {amt}₽! Можешь играть в казино.")
            logger_bot.answer_callback_query(call.id, f"✅ баланс {amt}₽ выдан")
            logger_bot.edit_message_reply_markup(cid, mid, reply_markup=None)
            logger_bot.send_message(cid, f"✅ баланс {amt}₽ выдан пользователю {uid}", reply_markup=admin_kb())
        except:
            logger_bot.answer_callback_query(call.id, "❌ не удалось отправить")

    # ── Рассылка ──────────────────────────────────
    elif act == "a_spam":
        db("INSERT OR REPLACE INTO admin_sessions VALUES (?,?)", (ADMIN_ID, "spam"))
        logger_bot.delete_message(cid, mid)
        logger_bot.send_message(cid, "📢 отправь текст или фото для рассылки (все пользователи бота-продаж):")

    # ── Промокоды ─────────────────────────────────
    elif act == "a_promos":
        promos = get_all_promos()
        if not promos:
            text = "🎟 <b>промокоды</b>\n\nнет промокодов\n\nсоздать: /create_promo КОД СКИДКА ЛИМИТ"
        else:
            lines = "\n".join(f"▫️ {code} — {disc}% (осталось: {left})" for code, disc, left in promos)
            text  = f"🎟 <b>промокоды</b>\n\n{lines}\n\nсоздать: /create_promo КОД СКИДКА ЛИМИТ"
        logger_bot.edit_message_text(text, cid, mid, parse_mode='HTML', reply_markup=admin_kb())

@logger_bot.message_handler(commands=['create_promo'])
def create_promo_cmd(m):
    if str(m.from_user.id) != ADMIN_ID:
        return
    parts = m.text.split()
    if len(parts) != 4:
        logger_bot.reply_to(m, "❌ формат: /create_promo КОД СКИДКА ЛИМИТ")
        return
    _, code, discount, limit = parts
    try:
        create_promo_code(code, int(discount), int(limit))
        logger_bot.reply_to(m, f"✅ промокод {code.upper()}: -{discount}%, {limit} использований")
    except:
        logger_bot.reply_to(m, "❌ ошибка")

@logger_bot.message_handler(func=lambda m: True, content_types=['text', 'photo'])
def admin_text(m):
    if str(m.from_user.id) != ADMIN_ID:
        return
    row = dbf("SELECT step FROM admin_sessions WHERE user_id=?", (ADMIN_ID,))
    if not row or row[0] != "spam":
        return
    users = dbfa("SELECT user_id FROM users")
    sent = failed = 0
    for (uid,) in users:
        try:
            if m.content_type == 'text':
                worker_bot.send_message(uid, m.text, parse_mode='HTML')
            else:
                photo   = m.photo[-1].file_id
                caption = m.caption or ""
                worker_bot.send_photo(uid, photo, caption=caption, parse_mode='HTML')
            sent += 1
            time.sleep(0.05)
        except:
            failed += 1
    logger_bot.reply_to(m, f"✅ рассылка: {sent} отправлено, {failed} ошибок", reply_markup=admin_kb())
    db("DELETE FROM admin_sessions WHERE user_id=?", (ADMIN_ID,))

# ========== ЗАПУСК ==========
def run_bot(bot_instance, name):
    while True:
        try:
            print(f"✅ {name} запущен")
            bot_instance.polling(none_stop=True, interval=3, timeout=30)
        except Exception as e:
            print(f"❌ {name}: {e}")
            time.sleep(5)

if __name__ == "__main__":
    set_current_bot(WORKER_BOT_TOKEN, "worker_bot")
    threading.Thread(target=monitor_bots, daemon=True).start()
    threading.Thread(target=run_bot, args=(main_bot,    "основной"), daemon=True).start()
    threading.Thread(target=run_bot, args=(worker_bot,  "рабочий"),  daemon=True).start()
    threading.Thread(target=run_bot, args=(logger_bot,  "логгер"),   daemon=True).start()
    print("✅ все боты запущены")
    while True:
        time.sleep(1)