import asyncio
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import random
import threading

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# 1. @BotFather dan olgan tokeningizni shu yerga qo'ying
BOT_TOKEN = "9184640870:AAEH1SktubZ1q2b3A8Ve5AvAWbeOZ-pLpLo"

DATA_FILE = "rejali_data.json"
UZ_OFFSET = timedelta(hours=5)

MOTIVATION_MESSAGES = [
    "{name}, boshlagan ishingizni oxiriga yetkazish o'zingizga bo'lgan ishonchni oshiradi. Davom eting!",
    "{name}, kichik qadamlar ham katta natijalarga olib boradi. Rejangizdagi navbatdagi ishga bir qarang.",
    "{name}, intizom - kayfiyatga bog'liq bo'lmagan harakatdir. Rejalaringizda bardavom bo'ling!",
    "{name}, bugungi harakatingiz ertangi natijangizni belgilaydi. Rejangizni yodda tuting!",
    "{name}, to'xtatmaslikning o'zi katta yutuq. Rejangizdagi vazifalarni birin-ketin yoping.",
]


class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"RejaLi bot is running")

    def log_message(self, format, *args):
        return


def run_dummy_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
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
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_user(data: dict, chat_id: str) -> dict:
    if chat_id not in data:
        data[chat_id] = {
            "name": None,
            "waiting_name": False,
            "waiting_task_period": None,
            "waiting_reminder": False,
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


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if not user.get("name"):
        user["waiting_name"] = True
        save_data(data)
        await update.message.reply_text(
            "Assalomu alaykum! Men RejaLi — rejalaringiz va vazifalaringizni tartibga soluvchi yordamchingizman.\n"
            "Sizga qanday murojaat qilay? Ismingizni yozing:"
        )
        return

    name = user["name"]
    await update.message.reply_text(
        f"Xush kelibsiz, {name}! RejaLi tayyor.\n\n"
        "Buyruqlar:\n"
        "/bugun — Bugungi rejalar\n"
        "/hafta — Haftalik rejalar\n"
        "/oy — Oylik rejalar\n"
        "/eslat — Eslatma qo'shish (masalan: /eslat 21:30 Kitob o'qish)\n"
        "/eslatmalar — Eslatmalar ro'yxati\n"
        "/ism — Ismni o'zgartirish"
    )


async def name_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    user["waiting_name"] = True
    save_data(data)
    await update.message.reply_text("Yangi ismingizni yozing:")


async def show_period_tasks(update: Update, period: str, label: str) -> None:
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    name = user.get("name") or "Do'stim"
    items = user["tasks"].get(period, [])

    if not items:
        msg = f"{name}, {label} rejangizda hali vazifa yo'q."
    else:
        lines = [f"📌 {name} — {label} rejalar:"]
        for i, t in enumerate(items, 1):
            mark = "✅" if t.get("done") else "⬜"
            lines.append(f"{i}. {mark} {t['title']}")
        msg = "\n".join(lines)

    await update.message.reply_text(msg, reply_markup=tasks_keyboard(user, period))


async def bugun_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "bugun", "bugungi")


async def hafta_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "hafta", "haftalik")


async def oy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_period_tasks(update, "oy", "oylik")


async def eslat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if len(context.args) < 2:
        await update.message.reply_text(
            "Format: /eslat HH:MM Vazifa matni\nMasalan: /eslat 21:00 Matematika mashqlari"
        )
        return

    time_str = context.args[0]
    task_text = " ".join(context.args[1:]).strip()
    try:
        datetime.strptime(time_str, "%H:%M")
    except ValueError:
        await update.message.reply_text("Vaqtni HH:MM ko'rinishida kiriting (masalan: 08:30 yoki 21:15).")
        return

    user["reminders"].append({"time": time_str, "text": task_text, "sent_today": ""})
    save_data(data)
    await update.message.reply_text(f"⏰ Eslatma saqlandi: {time_str} — {task_text} (Toshkent vaqti, UTC+5).")


async def eslatmalar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    reminders = user.get("reminders", [])
    if not reminders:
        await update.message.reply_text("Hozircha faol eslatmalar yo'q.")
        return
    lines = ["⏰ Faol eslatmalar:"]
    for idx, r in enumerate(reminders, 1):
        lines.append(f"{idx}. {r['time']} — {r['text']}")
    await update.message.reply_text("\n".join(lines))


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
        await update.message.reply_text(
            f"Juda yaxshi, {text}! Endi /bugun, /hafta, /oy yoki /eslat buyruqlaridan foydalanishingiz mumkin."
        )
        return

    period = user.get("waiting_task_period")
    if period in ("bugun", "hafta", "oy"):
        user["tasks"][period].append({"title": text, "done": False})
        user["waiting_task_period"] = None
        save_data(data)
        await update.message.reply_text(
            f"✅ Vazifa qo'shildi ({period}): {text}",
            reply_markup=tasks_keyboard(user, period),
        )
        return

    await update.message.reply_text("Vazifa qo'shish uchun /bugun, /hafta yoki /oy buyrug'ini bosing.")


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parts = query.data.split(":")
    action = parts[0]

    data = load_data()
    chat_id = str(query.message.chat_id)
    user = get_user(data, chat_id)

    if action == "toggle" and len(parts) == 3:
        _, period, idx_str = parts
        idx = int(idx_str)
        items = user["tasks"].get(period, [])
        if 0 <= idx < len(items):
            items[idx]["done"] = not items[idx].get("done", False)
            save_data(data)
            if items[idx]["done"]:
                name = user.get("name") or "Do'stim"
                mot = random.choice(MOTIVATION_MESSAGES).format(name=name)
                await query.message.reply_text(f"🎉 {mot}")
            await query.edit_message_reply_markup(reply_markup=tasks_keyboard(user, period))

    elif action == "add_task" and len(parts) == 2:
        _, period = parts
        user["waiting_task_period"] = period
        save_data(data)
        await query.message.reply_text(f"'{period}' ro'yxatiga qo'shiladigan vazifa matnini yuboring:")

    elif action == "clear_done" and len(parts) == 2:
        _, period = parts
        user["tasks"][period] = [t for t in user["tasks"].get(period, []) if not t.get("done")]
        save_data(data)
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
                except Exception:
                    pass

    if changed:
        save_data(data)


async def post_init(application) -> None:
    if application.job_queue:
        application.job_queue.run_repeating(check_reminders, interval=30, first=5)


def main() -> None:
    threading.Thread(target=run_dummy_server, daemon=True).start()

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("ism", name_cmd))
    app.add_handler(CommandHandler("bugun", bugun_cmd))
    app.add_handler(CommandHandler("hafta", hafta_cmd))
    app.add_handler(CommandHandler("oy", oy_cmd))
    app.add_handler(CommandHandler("eslat", eslat_cmd))
    app.add_handler(CommandHandler("eslatmalar", eslatmalar_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
