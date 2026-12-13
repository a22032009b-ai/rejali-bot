from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import os
import random
import threading
import time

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


def log_activity(update: Update, action: str) -> None:
    user = update.effective_user
    if user:
        name = user.full_name or "Ismsiz"
        username = f"@{user.username}" if user.username else "username_yoq"
        user_id = user.id
    else:
        name = "Noma'lum"
        username = "-"
        user_id = "-"
    logger.info(f"[ACTIVITY] {name} ({username} | ID: {user_id}) -> {action}")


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
            "waiting_name": False,
            "waiting_task_period": None,
            "tasks": {"bugun": [], "hafta": [], "oy": []},
            "reminders": [],
        }
    return data[chat_id]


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
    log_activity(update, "/start buyrug'ini bosdi")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if not user.get("name"):
        user["waiting_name"] = True
        save_data(data)
        await update.message.reply_text(
            "Assalomu alaykum! Men <b>RejaLi</b> — kunlik, haftalik va oylik rejalaringizni tartibga soluvchi yordamchingizman.\n\n"
            "Boshlash uchun sizga qanday murojaat qilay? <b>Ismingizni yozing:</b>",
            parse_mode="HTML",
        )
        return

    name = user["name"]
    await update.message.reply_text(
        f"Xush kelibsiz, <b>{name}</b>!\n\n{GUIDE_TEXT}",
        parse_mode="HTML",
        reply_markup=quick_start_keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/yordam buyrug'ini ochdi")
    await update.message.reply_text(GUIDE_TEXT, parse_mode="HTML", reply_markup=quick_start_keyboard())


async def name_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/ism buyrug'ini bosdi")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    user["waiting_name"] = True
    save_data(data)
    await update.message.reply_text("Yangi ismingizni yozing:")


def format_period_message(user: dict, period: str, label: str) -> str:
    name = user.get("name") or "Do'stim"
    items = user["tasks"].get(period, [])
    if not items:
        return (
            f"{name}, <b>{label}</b> rejangizda hali vazifa yo'q.\n"
            "Pastdagi <b>«➕ Vazifa qo'shish»</b> tugmasini bosib, birinchi vazifani kiriting!"
        )
    lines = [f"📌 <b>{name} — {label} rejalar:</b>"]
    for i, t in enumerate(items, 1):
        mark = "✅" if t.get("done") else "⬜"
        lines.append(f"{i}. {mark} {t['title']}")
    lines.append("\n<i>Vazifa ustiga bossangiz — bajarilgan belgilanadi.</i>")
    return "\n".join(lines)


async def show_period_tasks(update: Update, period: str, label: str) -> None:
    if not update.message:
        return
    log_activity(update, f"/{period} ro'yxatini ochdi")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    msg = format_period_message(user, period, label)
    await update.message.reply_text(msg, parse_mode="HTML", reply_markup=tasks_keyboard(user, period))


async def bugun_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "bugun", "bugungi")


async def hafta_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "hafta", "haftalik")


async def oy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "oy", "oylik")


async def eslat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if len(context.args) < 2:
        log_activity(update, "/eslat buyrug'ini noto'g'ri formatda yozdi")
        await update.message.reply_text(
            "Format: <code>/eslat HH:MM Vazifa matni</code>\n"
            "Masalan: <code>/eslat 21:00 Matematika mashqlari</code>",
            parse_mode="HTML",
        )
        return

    time_str = context.args[0]
    task_text = " ".join(context.args[1:]).strip()
    try:
        datetime.strptime(time_str, "%H:%M")
    except ValueError:
        log_activity(update, f"/eslat vaqtini xato kiritdi: {time_str}")
        await update.message.reply_text("Vaqtni HH:MM ko'rinishida kiriting (masalan: 08:30 yoki 21:15).")
        return

    user["reminders"].append({"time": time_str, "text": task_text, "sent_today": ""})
    save_data(data)
    log_activity(update, f"Eslatma qo'shdi: {time_str} — {task_text}")
    await update.message.reply_text(f"⏰ Eslatma saqlandi: <b>{time_str}</b> — {task_text} (Toshkent vaqti, UTC+5).", parse_mode="HTML")


async def eslatmalar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/eslatmalar ro'yxatini ochdi")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    reminders = user.get("reminders", [])
    if not reminders:
        await update.message.reply_text(
            "Hozircha faol eslatmalar yo'q.\nQo'shish uchun: <code>/eslat 20:00 Dars tayyorlash</code>",
            parse_mode="HTML",
        )
        return
    lines = ["⏰ <b>Faol eslatmalar:</b>"]
    for idx, r in enumerate(reminders, 1):
        lines.append(f"{idx}. <b>{r['time']}</b> — {r['text']}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if user.get("waiting_name"):
        user["name"] = text
        user["waiting_name"] = False
        save_data(data)
        log_activity(update, f"Ism kiritdi: {text}")
        await update.message.reply_text(
            f"Ajoyib, <b>{text}</b>! Tanishganimdan xursandman.\n\n{GUIDE_TEXT}",
            parse_mode="HTML",
            reply_markup=quick_start_keyboard(),
        )
        return

    period = user.get("waiting_task_period")
    if period in ("bugun", "hafta", "oy"):
        user["tasks"][period].append({"title": text, "done": False})
        user["waiting_task_period"] = None
        save_data(data)
        log_activity(update, f"Vazifa qo'shdi [{period}]: {text}")
        await update.message.reply_text(
            f"✅ Vazifa qo'shildi (<b>{period}</b>): {text}",
            parse_mode="HTML",
            reply_markup=tasks_keyboard(user, period),
        )
        return

    log_activity(update, f"Oddiy xabar yozdi: {text}")
    await update.message.reply_text(
        "Vazifa qo'shish uchun quyidagi tugmalardan foydalaning yoki /bugun buyrug'ini bosing:",
        reply_markup=quick_start_keyboard(),
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()
    parts = query.data.split(":")
    action = parts[0]

    data = load_data()
    chat_id = str(query.message.chat_id)
    user = get_user(data, chat_id)

    if action == "open_period" and len(parts) == 2:
        _, period = parts
        log_activity(update, f"Tugma orqali ochdi: {period}")
        labels = {"bugun": "bugungi", "hafta": "haftalik", "oy": "oylik"}
        msg = format_period_message(user, period, labels.get(period, period))
        await query.message.reply_text(msg, parse_mode="HTML", reply_markup=tasks_keyboard(user, period))

    elif action == "toggle" and len(parts) == 3:
        _, period, idx_str = parts
        idx = int(idx_str)
        items = user["tasks"].get(period, [])
        if 0 <= idx < len(items):
            items[idx]["done"] = not items[idx].get("done", False)
            save_data(data)
            holat = "bajardi ✅" if items[idx]["done"] else "bekor qildi ⬜"
            log_activity(update, f"Vazifani {holat} [{period}]: {items[idx]['title']}")
            if items[idx]["done"]:
                name = user.get("name") or "Do'stim"
                mot = random.choice(MOTIVATION_MESSAGES).format(name=name)
                await query.message.reply_text(f"🎉 {mot}")
            await query.edit_message_reply_markup(reply_markup=tasks_keyboard(user, period))

    elif action == "add_task" and len(parts) == 2:
        _, period = parts
        user["waiting_task_period"] = period
        save_data(data)
        log_activity(update, f"➕ Vazifa qo'shish tugmasini bosdi [{period}]")
        await query.message.reply_text(f"✍️ <b>{period}</b> ro'yxatiga qo'shiladigan vazifa matnini yuboring:", parse_mode="HTML")

    elif action == "clear_done" and len(parts) == 2:
        _, period = parts
        user["tasks"][period] = [t for t in user["tasks"].get(period, []) if not t.get("done")]
        save_data(data)
        log_activity(update, f"Bajarilgan vazifalarni tozaladi [{period}]")
        await query.edit_message_reply_markup(reply_markup=tasks_keyboard(user, period))


async def check_reminders(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = now_uz()
    current_hm = now.strftime("%H:%M")
    today_str = now.strftime("%Y-%m-%d")

    data = load_data()
    changed = False

    for chat_id, user in data.items():
        name = user.get("name") or "Do'stim"
        for rem in user.get("reminders", []):
            if rem.get("time") == current_hm and rem.get("sent_today") != today_str:
                rem["sent_today"] = today_str
                changed = True
                try:
                    await context.bot.send_message(
                        chat_id=int(chat_id),
                        text=f"⏰ Eslatma, {name}!\nVazifa: {rem['text']}",
                    )
                    logger.info(f"[ACTIVITY] Eslatma yuborildi ({name} | ID: {chat_id}) -> {rem['text']}")
                except Exception as e:
                    logger.error(f"Eslatma yuborishda xato: {e}")

    if changed:
        save_data(data)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if isinstance(err, Conflict):
        logger.warning("Conflict aniqlandi — qayta ulanish kutilmoqda.")
    elif isinstance(err, (TimedOut, NetworkError)):
        logger.warning(f"Tarmoq vaqtinchalik uzildi ({type(err).__name__}), davom etiladi.")
    else:
        logger.error(f"Kutilmagan xato: {err}")


async def post_init(application) -> None:
    await application.bot.delete_webhook(drop_pending_updates=True)
    if application.job_queue:
        application.job_queue.run_repeating(check_reminders, interval=30, first=5)


def build_app():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN topilmadi! Render Environment Variables ga BOT_TOKEN ni kiriting.")
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .pool_timeout(30.0)
        .post_init(post_init)
        .build()
    )
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("yordam", help_cmd))
    app.add_handler(CommandHandler("ism", name_cmd))
    app.add_handler(CommandHandler("bugun", bugun_cmd))
    app.add_handler(CommandHandler("hafta", hafta_cmd))
    app.add_handler(CommandHandler("oy", oy_cmd))
    app.add_handler(CommandHandler("eslat", eslat_cmd))
    app.add_handler(CommandHandler("eslatmalar", eslatmalar_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(error_handler)
    return app


def main() -> None:
    threading.Thread(target=run_dummy_server, daemon=True).start()

    while True:
        try:
            app = build_app()
            logger.info("RejaLi polling ishga tushdi...")
            app.run_polling(
                drop_pending_updates=True,
                allowed_updates=Update.ALL_TYPES,
                stop_signals=None,
            )
        except Conflict:
            logger.warning("Conflict sabab 10 soniya kutib qayta uriniladi...")
            time.sleep(10)
        except Exception as e:
            logger.error(f"Asosiy siklda xato: {e}. 5 soniyadan keyin qayta ishga tushadi...")
            time.sleep(5)


if __name__ == "__main__":
    main()
