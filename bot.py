from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import os
import random
import threading
import time

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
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

PERIOD_LABELS = {
    "bugun": "Bugungi",
    "erta": "Ertangi",
    "hafta": "Haftalik",
    "oy": "Oylik",
    "yil": "Yillik",
}

MOTIVATION_MESSAGES = [
    "{name}, boshlagan ishingizni oxiriga yetkazish o'zingizga bo'lgan ishonchni oshiradi. Davom eting!",
    "{name}, kichik qadamlar ham katta natijalarga olib boradi. Rejangizdagi navbatdagi ishga bir qarang.",
    "{name}, intizom - kayfiyatga bog'liq bo'lmagan harakatdir. Rejalaringizda bardavom bo'ling!",
    "{name}, bugungi harakatingiz ertangi natijangizni belgilaydi. Rejangizni yodda tuting!",
    "{name}, to'xtatmaslikning o'zi katta yutuq. Rejangizdagi vazifalarni birin-ketin yoping.",
]

GUIDE_TEXT = (
    "🧭 <b>RejaLi'ni qanday ishlatish mumkin?</b>\n\n"
    "• Pastdagi tugmalardan <b>Bugun</b>, <b>Erta</b>, <b>Haftalik</b>, <b>Oylik</b> yoki <b>Yillik</b> reja bo'limini tanlang va <b>«➕ Vazifa qo'shish»</b> orqali vazifa kiriting.\n"
    "• <b>«📋 Rejalarim»</b> tugmasini bosib kunlik, haftalik, oylik yoki yillik vazifalarni ko'ring va bajarilganini belgilang.\n"
    "• <b>«⏰ Eslatma qo'shish»</b> tugmasini bosing yoki quyidagicha yozing:\n"
    "<code>/eslat 20:30 Kitob o'qish</code>\n\n"
    "📌 <b>Qo'shimcha buyruqlar:</b> /ism, /yordam, /eslatmalar"
)


def main_reply_keyboard() -> ReplyKeyboardMarkup:
    keyboard = [
        [KeyboardButton("⏰ Eslatma qo'shish")],
        [KeyboardButton("📅 Bugun uchun reja"), KeyboardButton("🌅 Erta uchun reja")],
        [KeyboardButton("📆 Haftalik reja"), KeyboardButton("🗓 Oylik reja")],
        [KeyboardButton("🎯 Yillik reja"), KeyboardButton("📋 Rejalarim")],
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def rejalarim_choice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📅 Kunlik (Bugun)", callback_data="view_period:bugun"),
                InlineKeyboardButton("🌅 Erta", callback_data="view_period:erta"),
            ],
            [
                InlineKeyboardButton("📆 Haftalik", callback_data="view_period:hafta"),
                InlineKeyboardButton("🗓 Oylik", callback_data="view_period:oy"),
            ],
            [
                InlineKeyboardButton("🎯 Yillik", callback_data="view_period:yil"),
            ],
        ]
    )


def period_menu_keyboard(period: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ Vazifa qo'shish", callback_data=f"add_task:{period}")],
            [InlineKeyboardButton("📋 Vazifalarni ko'rish / belgilash", callback_data=f"view_period:{period}")],
        ]
    )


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
    rows.append([InlineKeyboardButton("↩️ Rejalarim tanloviga qaytish", callback_data="back_rejalarim")])
    return InlineKeyboardMarkup(rows)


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
    if chat_id not in data or not isinstance(data[chat_id], dict):
        data[chat_id] = {}
    u = data[chat_id]
    u.setdefault("name", None)
    u.setdefault("waiting_name", False)
    u.setdefault("waiting_task_period", None)
    u.setdefault("waiting_reminder", False)
    u.setdefault("tasks", {"bugun": [], "erta": [], "hafta": [], "oy": [], "yil": []})
    for p in ("bugun", "erta", "hafta", "oy", "yil"):
        u["tasks"].setdefault(p, [])
    u.setdefault("reminders", [])
    u.setdefault("last_pct", {"bugun": None, "hafta": None, "oy": None, "yil": None})
    u.setdefault("last_eval", {})
    return u


def log_activity(update: Update, action: str) -> None:
    user = update.effective_user
    name = user.full_name if user and user.full_name else "Ismsiz"
    username = f"@{user.username}" if user and user.username else "username_yoq"
    uid = user.id if user else "-"
    logger.info(f"[ACTIVITY] {name} ({username} | ID: {uid}) -> {action}")


def calc_completion_pct(items: list) -> int:
    if not items:
        return 0
    done_cnt = sum(1 for t in items if t.get("done"))
    return round((done_cnt / len(items)) * 100)


def build_comparison_text(period: str, current_pct: int, prev_pct) -> str:
    label = PERIOD_LABELS.get(period, period)
    if prev_pct is None:
        return (
            f"📊 <b>{label} reja muddati yakunlandi!</b>\n"
            f"Bajarilish ko'rsatkichi: <b>{current_pct}%</b>.\n"
            f"Bu birinchi hisob-kitob — keyingi safar oldingi natija bilan solishtiriladi."
        )
    diff = current_pct - prev_pct
    if diff > 0:
        trend = f"📈 <b>O'sish bor!</b> Oldingi safarga nisbatan <b>+{diff}%</b> yuqori."
    elif diff < 0:
        trend = f"📉 <b>Susayish bor.</b> Oldingi safarga nisbatan <b>{diff}%</b> past."
    else:
        trend = "➖ <b>O'zgarishsiz (0%).</b> Oldingi safargi natija saqlandi."

    return (
        f"📊 <b>{label} reja muddati yakunlandi!</b>\n"
        f"Joriy bajarilish: <b>{current_pct}%</b> (oldingi safar: <b>{prev_pct}%</b>)\n"
        f"{trend}"
    )


def format_period_message(user: dict, period: str) -> str:
    name = user.get("name") or "Do'stim"
    label = PERIOD_LABELS.get(period, period)
    items = user["tasks"].get(period, [])
    if not items:
        return (
            f"{name}, <b>{label}</b> rejangizda hali vazifa yo'q.\n"
            "<b>«➕ Vazifa qo'shish»</b> tugmasini bosib, vazifa kiriting!"
        )
    done_cnt = sum(1 for t in items if t.get("done"))
    pct = calc_completion_pct(items)
    lines = [f"📌 <b>{name} — {label} rejalar ({done_cnt}/{len(items)} — {pct}%):</b>"]
    for i, t in enumerate(items, 1):
        mark = "✅" if t.get("done") else "⬜"
        lines.append(f"{i}. {mark} {t['title']}")
    lines.append("\n<i>Vazifa tugmasini bossangiz — bajarilgan belgilanadi.</i>")
    return "\n".join(lines)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/start")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if not user.get("name"):
        user["waiting_name"] = True
        save_data(data)
        await update.message.reply_text(
            "Assalomu alaykum! Men <b>RejaLi</b> — kunlik, ertangi, haftalik, oylik va yillik rejalaringizni tartibga soluvchi yordamchingizman.\n\n"
            "Boshlash uchun ismingizni yozing:",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    save_data(data)
    await update.message.reply_text(
        f"Xush kelibsiz, <b>{user['name']}</b>!\n\n{GUIDE_TEXT}",
        parse_mode="HTML",
        reply_markup=main_reply_keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/yordam")
    await update.message.reply_text(GUIDE_TEXT, parse_mode="HTML", reply_markup=main_reply_keyboard())


async def name_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/ism")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    user["waiting_name"] = True
    save_data(data)
    await update.message.reply_text("Yangi ismingizni yozing:", reply_markup=main_reply_keyboard())


async def rejalarim_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "Rejalarim tanlovini ochdi")
    await update.message.reply_text(
        "📋 <b>Qaysi rejalaringizni ko'rmoqchisiz?</b> Tanlang:",
        parse_mode="HTML",
        reply_markup=rejalarim_choice_keyboard(),
    )


async def add_reminder_entry(update: Update, context: ContextTypes.DEFAULT_TYPE, raw_args: list) -> None:
    if not update.message:
        return
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    if len(raw_args) < 2:
        user["waiting_reminder"] = True
        save_data(data)
        await update.message.reply_text(
            "⏰ Eslatma qo'shish uchun vaqt va matnni yozing:\n"
            "Masalan: <code>21:00 Matematika mashqlari</code>\n"
            "Yoki buyruq bilan: <code>/eslat 21:00 Matematika mashqlari</code>",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    time_str = raw_args[0].strip()
    task_text = " ".join(raw_args[1:]).strip()
    try:
        datetime.strptime(time_str, "%H:%M")
    except ValueError:
        await update.message.reply_text(
            "Vaqtni HH:MM ko'rinishida kiriting (masalan: <code>08:30</code> yoki <code>21:15</code>).",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    user["reminders"].append({"time": time_str, "text": task_text, "sent_today": ""})
    user["waiting_reminder"] = False
    save_data(data)
    log_activity(update, f"Eslatma qo'shdi: {time_str} — {task_text}")
    await update.message.reply_text(
        f"⏰ Eslatma saqlandi: <b>{time_str}</b> — {task_text} (Toshkent vaqti, UTC+5).",
        parse_mode="HTML",
        reply_markup=main_reply_keyboard(),
    )


async def eslat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await add_reminder_entry(update, context, context.args or [])


async def eslatmalar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    log_activity(update, "/eslatmalar")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    reminders = user.get("reminders", [])
    if not reminders:
        await update.message.reply_text(
            "Hozircha faol eslatmalar yo'q.\n<b>«⏰ Eslatma qo'shish»</b> tugmasini bosing.",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return
    lines = ["⏰ <b>Faol eslatmalar:</b>"]
    for idx, r in enumerate(reminders, 1):
        lines.append(f"{idx}. <b>{r['time']}</b> — {r['text']}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML", reply_markup=main_reply_keyboard())


async def open_period_creator(update: Update, period: str) -> None:
    if not update.message:
        return
    log_activity(update, f"Bo'lim tanladi: {period}")
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)
    user["waiting_task_period"] = None
    user["waiting_reminder"] = False
    save_data(data)

    label = PERIOD_LABELS.get(period, period)
    await update.message.reply_text(
        f"🗂 <b>{label} reja bo'limi</b>\nVazifa kiritish uchun pastdagi <b>«➕ Vazifa qo'shish»</b> tugmasini bosing:",
        parse_mode="HTML",
        reply_markup=period_menu_keyboard(period),
    )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    data = load_data()
    chat_id = str(update.effective_chat.id)
    user = get_user(data, chat_id)

    reply_period_map = {
        "📅 Bugun uchun reja": "bugun",
        "🌅 Erta uchun reja": "erta",
        "📆 Haftalik reja": "hafta",
        "🗓 Oylik reja": "oy",
        "🎯 Yillik reja": "yil",
    }

    if text == "⏰ Eslatma qo'shish":
        log_activity(update, "Eslatma qo'shish tugmasini bosdi")
        user["waiting_reminder"] = True
        user["waiting_task_period"] = None
        save_data(data)
        await update.message.reply_text(
            "⏰ Eslatma vaqti va matnini yuboring.\nMasalan: <code>20:30 Kitob o'qish</code>",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    if text == "📋 Rejalarim":
        user["waiting_task_period"] = None
        user["waiting_reminder"] = False
        save_data(data)
        await rejalarim_cmd(update, context)
        return

    if text in reply_period_map:
        await open_period_creator(update, reply_period_map[text])
        return

    if user.get("waiting_name"):
        user["name"] = text
        user["waiting_name"] = False
        save_data(data)
        log_activity(update, f"Ism kiritdi: {text}")
        await update.message.reply_text(
            f"Ajoyib, <b>{text}</b>! Tanishganimdan xursandman.\n\n{GUIDE_TEXT}",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    if user.get("waiting_reminder"):
        parts = text.split(maxsplit=1)
        await add_reminder_entry(update, context, parts)
        return

    period = user.get("waiting_task_period")
    if period in PERIOD_LABELS:
        user["tasks"][period].append({"title": text, "done": False})
        user["waiting_task_period"] = None
        save_data(data)
        log_activity(update, f"Vazifa qo'shdi [{period}]: {text}")
        label = PERIOD_LABELS[period]
        await update.message.reply_text(
            f"✅ Vazifa qo'shildi (<b>{label}</b>): {text}\n\n{format_period_message(user, period)}",
            parse_mode="HTML",
            reply_markup=period_menu_keyboard(period),
        )
        return

    log_activity(update, f"Xabar yozdi: {text}")
    await update.message.reply_text(
        "Pastdagi tugmalardan kerakli bo'limni tanlang:",
        reply_markup=main_reply_keyboard(),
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

    if action == "back_rejalarim":
        await query.message.reply_text(
            "📋 <b>Qaysi rejalaringizni ko'rmoqchisiz?</b> Tanlang:",
            parse_mode="HTML",
            reply_markup=rejalarim_choice_keyboard(),
        )

    elif action == "view_period" and len(parts) == 2:
        _, period = parts
        if period in PERIOD_LABELS:
            log_activity(update, f"Rejalarim -> {period}")
            msg = format_period_message(user, period)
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
            await query.edit_message_text(
                format_period_message(user, period),
                parse_mode="HTML",
                reply_markup=tasks_keyboard(user, period),
            )

    elif action == "add_task" and len(parts) == 2:
        _, period = parts
        if period in PERIOD_LABELS:
            user["waiting_task_period"] = period
            user["waiting_reminder"] = False
            save_data(data)
            label = PERIOD_LABELS[period]
            log_activity(update, f"Vazifa qo'shish [{period}]")
            await query.message.reply_text(
                f"✍️ <b>{label}</b> ro'yxatiga qo'shiladigan vazifani yozib yuboring:",
                parse_mode="HTML",
            )

    elif action == "clear_done" and len(parts) == 2:
        _, period = parts
        if period in PERIOD_LABELS:
            user["tasks"][period] = [t for t in user["tasks"].get(period, []) if not t.get("done")]
            save_data(data)
            log_activity(update, f"Bajarilganlarni tozalandi [{period}]")
            await query.edit_message_text(
                format_period_message(user, period),
                parse_mode="HTML",
                reply_markup=tasks_keyboard(user, period),
            )


async def evaluate_periods_if_due(context: ContextTypes.DEFAULT_TYPE, now: datetime, data: dict) -> bool:
    changed = False
    hm = now.strftime("%H:%M")
    today_str = now.strftime("%Y-%m-%d")
    is_end_of_day = hm == "23:59"
    is_end_of_week = is_end_of_day and now.weekday() == 6  # Yakshanba 23:59
    is_end_of_month = is_end_of_day and (now + timedelta(days=1)).day == 1
    is_end_of_year = is_end_of_day and now.month == 12 and now.day == 31

    for chat_id, info in data.items():
        if not isinstance(info, dict):
            continue
        u = get_user(data, chat_id)
        last_eval = u["last_eval"]

        # Kun yakuni (23:59): 'bugun' hisoblanadi, keyin 'erta' vazifalari 'bugun'ga o'tadi
        if is_end_of_day and last_eval.get("bugun") != today_str:
            items = u["tasks"].get("bugun", [])
            if items:
                pct = calc_completion_pct(items)
                prev = u["last_pct"].get("bugun")
                u["last_pct"]["bugun"] = pct
                last_eval["bugun"] = today_str
                changed = True
                try:
                    await context.bot.send_message(
                        chat_id=int(chat_id),
                        text=build_comparison_text("bugun", pct, prev),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.error(f"Kunlik hisobot xatosi ({chat_id}): {e}")
            else:
                last_eval["bugun"] = today_str
                changed = True

            if u["tasks"].get("erta"):
                u["tasks"]["bugun"].extend(u["tasks"]["erta"])
                u["tasks"]["erta"] = []
                changed = True

        # Hafta yakuni
        week_key = f"{now.isocalendar().year}-W{now.isocalendar().week}"
        if is_end_of_week and last_eval.get("hafta") != week_key:
            items = u["tasks"].get("hafta", [])
            if items:
                pct = calc_completion_pct(items)
                prev = u["last_pct"].get("hafta")
                u["last_pct"]["hafta"] = pct
                last_eval["hafta"] = week_key
                changed = True
                try:
                    await context.bot.send_message(
                        chat_id=int(chat_id),
                        text=build_comparison_text("hafta", pct, prev),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.error(f"Haftalik hisobot xatosi ({chat_id}): {e}")
            else:
                last_eval["hafta"] = week_key
                changed = True

        # Oy yakuni
        month_key = now.strftime("%Y-%m")
        if is_end_of_month and last_eval.get("oy") != month_key:
            items = u["tasks"].get("oy", [])
            if items:
                pct = calc_completion_pct(items)
                prev = u["last_pct"].get("oy")
                u["last_pct"]["oy"] = pct
                last_eval["oy"] = month_key
                changed = True
                try:
                    await context.bot.send_message(
                        chat_id=int(chat_id),
                        text=build_comparison_text("oy", pct, prev),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.error(f"Oylik hisobot xatosi ({chat_id}): {e}")
            else:
                last_eval["oy"] = month_key
                changed = True

        # Yil yakuni
        year_key = now.strftime("%Y")
        if is_end_of_year and last_eval.get("yil") != year_key:
            items = u["tasks"].get("yil", [])
            if items:
                pct = calc_completion_pct(items)
                prev = u["last_pct"].get("yil")
                u["last_pct"]["yil"] = pct
                last_eval["yil"] = year_key
                changed = True
                try:
                    await context.bot.send_message(
                        chat_id=int(chat_id),
                        text=build_comparison_text("yil", pct, prev),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.error(f"Yillik hisobot xatosi ({chat_id}): {e}")
            else:
                last_eval["yil"] = year_key
                changed = True

    return changed


async def check_reminders_and_periods(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = now_uz()
    current_hm = now.strftime("%H:%M")
    today_str = now.strftime("%Y-%m-%d")

    data = load_data()
    changed = False

    for chat_id, info in data.items():
        if not isinstance(info, dict):
            continue
        user = get_user(data, chat_id)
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

    if await evaluate_periods_if_due(context, now, data):
        changed = True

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
        application.job_queue.run_repeating(check_reminders_and_periods, interval=30, first=5)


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
    app.add_handler(CommandHandler("rejalarim", rejalarim_cmd))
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
