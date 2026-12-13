from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import os
import random
import threading
import time
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import Conflict, NetworkError, TimedOut
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("RejaLi")

BOT_TOKEN = (
    os.environ.get("BOT_TOKEN", "").strip()
    or "9184640870:AAHn3Nu1phzF8t2wpSs8m2jkfnnNXqEVRgA"
)
DATA_FILE = "rejali_data.json"
UZ_OFFSET = timedelta(hours=5)
ADMIN_USERNAME = "shottamizz"

MOTIVATION_MESSAGES = [
    "{name}, boshlagan ishingizni oxiriga yetkazish o'zingizga bo'lgan ishonchni oshiradi. Davom eting!",
    "{name}, kichik qadamlar ham katta natijalarga olib boradi. Rejangizdagi navbatdagi ishga bir qarang.",
    "{name}, intizom - kayfiyatga bog'liq bo'lmagan harakatdir. Rejalaringizda bardavom bo'ling!",
    "{name}, bugungi harakatingiz ertangi natijangizni belgilaydi. Rejangizni yodda tuting!",
    "{name}, to'xtatmaslikning o'zi katta yutuq. Rejangizdagi vazifalarni birin-ketin yoping.",
]

GUIDE_TEXT = (
    "🧭 <b>RejaLi'ni qanday ishlatish mumkin?</b>\n\n"
    "1️⃣ <b>Reja tuzing:</b> /bugun, /hafta yoki /oy buyrug'ini bosing va <b>«➕ Vazifa qo'shish»</b> tugmasi orqali vazifa yozing.\n"
    "2️⃣ <b>Bajarilganini belgilang:</b> Vazifa tugmasini bossangiz ✅ belgisi qo'yiladi va sizga motivatsiya beriladi.\n"
    "3️⃣ <b>Eslatma qo'ying:</b> Vaqti kelganda eslatish uchun yozing:\n"
    "<code>/eslat 20:30 Kitob o'qish</code>\n\n"
    "📌 <b>Barcha buyruqlar:</b>\n"
    "/bugun — Bugungi rejalar\n"
    "/hafta — Haftalik rejalar\n"
    "/oy — Oylik rejalar\n"
    "/eslat — Eslatma qo'shish\n"
    "/eslatmalar — Eslatmalar ro'yxati\n"
    "/ism — Ismni o'zgartirish\n"
    "/yordam — Qo'llanmani ko'rish"
)


class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"RejaLi bot is alive")

    def log_message(self, format, *args):
        return


def run_dummy_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    logger.info(f"HTTP HealthCheck server listening on 0.0.0.0:{port}")
    server.serve_forever()


def now_uz() -> datetime:
    return datetime.utcnow() + UZ_OFFSET


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_data(data: dict) -> None:
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logger.error(f"Ma'lumotni saqlashda xato: {e}")


def get_user(data: dict, chat_id: str) -> dict:
    if chat_id not in data:
        data[chat_id] = {
            "name": None,
            "tg_name": None,
            "username": None,
            "waiting_name": False,
            "waiting_task_period": None,
            "tasks": {"bugun": [], "hafta": [], "oy": []},
            "reminders": [],
            "last_action": "",
        }
    return data[chat_id]


def sync_admin_and_profile(update: Update, data: dict) -> None:
    user = update.effective_user
    if not user:
        return
    chat_id = str(update.effective_chat.id)
    profile = get_user(data, chat_id)
    profile["tg_name"] = user.full_name or "Ismsiz"
    profile["username"] = user.username or ""
    if user.username and user.username.lower() == ADMIN_USERNAME.lower():
        data["_admin_chat_id"] = user.id


async def notify_admin(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    action: str,
    data: Optional[dict] = None,
) -> None:
    user = update.effective_user
    if not user:
        return
    name = user.full_name or "Ismsiz"
    username = f"@{user.username}" if user.username else "username_yoq"
    user_id = user.id
    vaqt = now_uz().strftime("%H:%M:%S")
    logger.info(f"[ACTIVITY] {name} ({username} | ID: {user_id}) -> {action}")

    local_data = data if data is not None else load_data()
    sync_admin_and_profile(update, local_data)

    chat_id = str(update.effective_chat.id)
    if chat_id in local_data and isinstance(local_data[chat_id], dict):
        local_data[chat_id]["last_action"] = f"{vaqt} — {action}"

    admin_id = local_data.get("_admin_chat_id")
    if data is None:
        save_data(local_data)

    if admin_id and user_id != admin_id:
        try:
            await context.bot.send_message(
                chat_id=int(admin_id),
                text=(
                    f"👁 <b>Yangi harakat ({vaqt})</b>\n"
                    f"👤 <b>Kim:</b> {name} ({username})\n"
                    f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
                    f"📌 <b>Nima qildi:</b> {action}"
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error(f"Adminga xabar yuborishda xato: {e}")


def tasks_keyboard(user: dict, period: str) -> InlineKeyboardMarkup:
    items = user["tasks"].get(period, [])
    rows = []
    for idx, item in enumerate(items):
        status = "✅" if item.get("done") else "⬜"
        text = f"{status} {item['title']}"
        rows.append([InlineKeyboardButton(text, callback_data=f"toggle:{period}:{idx}")])
    rows.append(
        [
            InlineKeyboardButton("➕ Vazifa qo'shish", callback_data=f"add_task:{period}"),
            InlineKeyboardButton("🗑 Bajarilganlarni tozalash", callback_data=f"clear_done:{period}"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def quick_start_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ Bugungi vazifa qo'shish", callback_data="add_task:bugun")],
            [InlineKeyboardButton("📋 Bugungi rejalarim", callback_data="open_period:bugun")],
        ]
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    await notify_admin(update, context, "/start buyrug'ini bosdi", data)

    if not user.get("name"):
        user["waiting_name"] = True
        save_data(data)
        await update.message.reply_text(
            "Assalomu alaykum! Men <b>RejaLi</b> — kunlik, haftalik va oylik rejalaringizni tartibga soluvchi yordamchingizman.\n\n"
            "Boshlash uchun sizga qanday murojaat qilay? <b>Ismingizni yozing:</b>",
            parse_mode="HTML",
        )
        return

    save_data(data)
    name = user["name"]
    await update.message.reply_text(
        f"Xush kelibsiz, <b>{name}</b>!\n\n{GUIDE_TEXT}",
        parse_mode="HTML",
        reply_markup=quick_start_keyboard(),
    )


async def kimlar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    data = load_data()
    sync_admin_and_profile(update, data)
    save_data(data)

    admin_id = data.get("_admin_chat_id")
    if update.effective_user.id != admin_id:
        return

    lines = ["📊 <b>Botdan foydalanayotganlar ro'yxati:</b>\n"]
    count = 0
    for cid, info in data.items():
        if cid.startswith("_") or not isinstance(
