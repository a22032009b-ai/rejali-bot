import asyncio
import json
import os
import random
from datetime import datetime, timedelta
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

MOTIVATION_MESSAGES = [
    "{name}, boshlagan ishingizni oxiriga yetkazish o'zingizga bo'lgan ishonchni oshiradi. Davom eting!",
    "{name}, kichik qadamlar ham katta natijalarga olib boradi. Rejangizdagi navbatdagi ishga bir qarang.",
    "{name}, intizom — kayfiyatga bog'liq bo'lmagan harakatdir. Rejalaringizda bardavom bo'ling!",
    "{name}, bugungi harakatingiz ertangi natijangizni belgilaydi. Rejangizni yodda tuting!",
    "{name}, to'xtab qolmaslikning o'zi katta yutuq. Rejangizdagi vazifalarni birin-ketin yoping.",
]


def default_user_data() -> dict:
    return {
        "name": None,
        "waiting_for_name": False,
        "todos": [],      # {"id": int, "period": "daily|weekly|monthly|yearly", "title": str, "due_date": "YYYY-MM-DD", "done": bool|None, "last_nudge": str|None, "reported": bool}
        "reminders": [],  # {"id": int, "title": str, "date": "YYYY-MM-DD", "time": "HH:MM|None", "is_today_timed": bool, "status": "pending|done|cancelled", "last_alert": str|None, "exact_sent": bool}
        "history": {      # oxirgi yakunlangan ko'rsatkich (foiz) har bir toifa uchun
            "daily": None,
            "weekly": None,
            "monthly": None,
            "yearly": None,
        },
    }


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"users": {}, "next_id": 1}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return {"users": {}, "next_id": 1}
            data.setdefault("users", {})
            data.setdefault("next_id", 1)
            return data
    except (json.JSONDecodeError, OSError):
        return {"users": {}, "next_id": 1}


def save_data(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


store = load_data()


def get_user(chat_id: int) -> dict:
    key = str(chat_id)
    if key not in store["users"]:
        store["users"][key] = default_user_data()
    u = store["users"][key]
    u.setdefault("name", None)
    u.setdefault("waiting_for_name", False)
    u.setdefault("todos", [])
    u.setdefault("reminders", [])
    u.setdefault("history", {"daily": None, "weekly": None, "monthly": None, "yearly": None})
    return u


def gen_id() -> int:
    val = store["next_id"]
    store["next_id"] += 1
    return val


def period_label(period: str) -> str:
    return {
        "daily": "Kunlik",
        "weekly": "Haftalik",
        "monthly": "Oylik",
        "yearly": "Yillik",
    }.get(period, period)


def parse_period_arg(raw: str) -> str | None:
    mapping = {
        "kun": "daily",
        "kunlik": "daily",
        "daily": "daily",
        "hafta": "weekly",
        "haftalik": "weekly",
        "weekly": "weekly",
        "oy": "monthly",
        "oylik": "monthly",
        "monthly": "monthly",
        "yil": "yearly",
        "yillik": "yearly",
        "yearly": "yearly",
    }
    return mapping.get(raw.lower().strip())


def parse_date_token(token: str) -> str | None:
    t = token.lower().strip()
    today = datetime.now().date()
    if t in ("bugun", "today"):
        return today.strftime("%Y-%m-%d")
    if t in ("erta", "ertaga", "tomorrow"):
        return (today + timedelta(days=1)).strftime("%Y-%m-%d")
    if t in ("indinga",):
        return (today + timedelta(days=2)).strftime("%Y-%m-%d")
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m"):
        try:
            dt = datetime.strptime(t, fmt)
            year = today.year if fmt == "%d.%m" else dt.year
            return datetime(year, dt.month, dt.day).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def default_end_date_for_period(period: str, start_date_str: str) -> str:
    d = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    if period == "daily":
        return d.strftime("%Y-%m-%d")
    if period == "weekly":
        return (d + timedelta(days=6)).strftime("%Y-%m-%d")
    if period == "monthly":
        return (d + timedelta(days=29)).strftime("%Y-%m-%d")
    if period == "yearly":
        return (d + timedelta(days=364)).strftime("%Y-%m-%d")
    return d.strftime("%Y-%m-%d")


def welcome_guide_text(name: str | None) -> str:
    greeting = f"Assalomu alaykum, *{name}*!" if name else "Assalomu alaykum!"
    return (
        f"{greeting} Men *RejaLi* botiman — sizning shaxsiy rejalashtirish, eslatma va intizom yordamchingizman.\n\n"
        "📌 *Men nimalar qila olaman?*\n"
        "1️⃣ *Ismingiz bilan murojaat:* Sizga faqat o'zingiz kiritgan ismingiz bilan xabar beraman.\n"
        "2️⃣ *To-Do List (Kunlik, Haftalik, Oylik, Yillik):* Rejalar qo'shasiz, qaysi sanagacha/kunga ekanini ko'rasiz va *bajarildi (✅)* yoki *bajarilmadi (❌)* deb belgilaysiz.\n"
        "3️⃣ *Ruhlantiruvchi xabarlar:*\n"
        "   • *Kunlik* planda — taxminan har *2–3 soatda* ruhlantiraman.\n"
        "   • *Haftalik* planda — *har kuni* ruhlantiraman.\n"
        "   • *Oylik* planda — *haftada 2 marta* ruhlantiraman.\n"
        "   • *Yillik* planda — *har oy* ruhlantiraman.\n"
        "4️⃣ *Eslatmalar:*\n"
        "   • *Bugungi* kunga aniq soat (`HH:MM`) qo'ysangiz — *aynan o'sha vaqtda* eslataman.\n"
        "   • *Ertaga yoki undan keyingi kunlarga* eslatma qo'ysangiz — *Bajarildi* yoki *Bekor qilindi* tugmasini bosmaguningizcha *har 2 soatda* eslatib turaman.\n"
        "5️⃣ *Foiz va o'sish/kamayish tahlili:* Muddati tugaganda bajarilgan/bajarilmagan holatga qarab *foiz (%)* chiqaraman va shu toifadagi *oldingi to-do listga nisbatan* qanchaga oshgani yoki kamayganini aytaman.\n\n"
        "🛠 *Asosiy buyruqlar:*\n"
        "• `/ism` — ismingizni o'zgartirish\n"
        "• `/todo <kunlik|haftalik|oylik|yillik> [sana] <vazifa>` — to-do qo'shish\n"
        "  Masalan: `/todo kunlik bugun Matematika masalalarini ishlash`\n"
        "  Masalan: `/todo haftalik 19.12.2026 Ingliz tili kitobini tugatish`\n"
        "• `/todos` — to-do ro'yxatini ko'rish va ✅ / ❌ belgilash\n"
        "• `/eslat <sana> [HH:MM] <matn>` — eslatma qo'shish\n"
        "  Masalan: `/eslat bugun 16:30 Ustoz bilan uchrashuv`\n"
        "  Masalan: `/eslat ertaga Ustoz bilan uchrashuv`\n"
        "• `/eslatmalar` — faol eslatmalarni ko'rish\n"
        "• `/yakun <kunlik|haftalik|oylik|yillik>` — toifa bo'yicha foiz va oldingi natija bilan solishtirmani ko'rish"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    u["waiting_for_name"] = True
    save_data(store)

    text = (
        welcome_guide_text(u["name"])
        + "\n\n✍️ *Davom etish uchun ismingizni yozib yuboring:*\n"
          "(Masalan: *Asadbek*)"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def change_name_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    u["waiting_for_name"] = True
    save_data(store)
    await update.message.reply_text("Yangi ismingizni yozib yuboring:")


async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    text = (update.message.text or "").strip()

    if u.get("waiting_for_name") or not u.get("name"):
        if not text or len(text) > 50:
            await update.message.reply_text("Iltimos, ismingizni qisqa va aniq yozing.")
            return
        u["name"] = text
        u["waiting_for_name"] = False
        save_data(store)
        await update.message.reply_text(
            f"Juda soz, *{u['name']}*! Bundan buyon sizga faqat shu ism bilan murojaat qilaman.\n"
            "Barcha buyruqlarni ko'rish uchun `/start` yoki `/todos` ni bosing.",
            parse_mode="Markdown",
        )
        return

    await update.message.reply_text(
        f"{u['name']}, buyruqlardan foydalaning: `/todo`, `/todos`, `/eslat`, `/eslatmalar`, `/yakun` yoki `/start`.",
        parse_mode="Markdown",
    )


async def add_todo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"

    if len(context.args) < 2:
        await update.message.reply_text(
            f"{name}, format: `/todo <kunlik|haftalik|oylik|yillik> [sana] <vazifa>`\n"
            "Masalan: `/todo kunlik bugun Kitob o'qish` yoki `/todo oylik 12.01.2027 Loyihani yakunlash`",
            parse_mode="Markdown",
        )
        return

    period = parse_period_arg(context.args[0])
    if not period:
        await update.message.reply_text(
            f"{name}, muddat turini `kunlik`, `haftalik`, `oylik` yoki `yillik` deb kiriting.",
            parse_mode="Markdown",
        )
        return

    rest = context.args[1:]
    parsed_date = parse_date_token(rest[0])
    if parsed_date and len(rest) >= 2:
        start_date = parsed_date
        title = " ".join(rest[1:])
    else:
        start_date = datetime.now().strftime("%Y-%m-%d")
        title = " ".join(rest)

    due_date = default_end_date_for_period(period, start_date)

    item = {
        "id": gen_id(),
        "period": period,
        "title": title,
        "due_date": due_date,
        "done": None,          # None = kutilmoqda, True = bajarildi, False = bajarilmadi
        "last_nudge": None,
        "reported": False,
    }
    u["todos"].append(item)
    save_data(store)

    await update.message.reply_text(
        f"✅ *{name}*, yangi to-do qo'shildi!\n"
        f"• Toifa: *{period_label(period)}*\n"
        f"• Sana / Muddat: *{due_date}*\n"
        f"• Vazifa: {title}",
        parse_mode="Markdown",
    )


async def list_todos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"

    if not u["todos"]:
        await update.message.reply_text(
            f"{name}, hozircha to-do ro'yxatingiz bo'sh. `/todo kunlik Vazifa` orqali qo'shing.",
            parse_mode="Markdown",
        )
        return

    await update.message.reply_text(
        f"📋 *{name}*ning To-Do ro'yxati (har bir band uchun ✅ yoki ❌ bosing):",
        parse_mode="Markdown",
    )

    for t in u["todos"]:
        if t["done"] is True:
            status_icon = "✅ Bajarildi"
        elif t["done"] is False:
            status_icon = "❌ Bajarilmadi"
        else:
            status_icon = "⏳ Kutilmoqda"

        msg = (
            f"*{t['title']}*\n"
            f"📅 Muddat: `{t['due_date']}` | 🗂 Toifa: *{period_label(t['period'])}*\n"
            f"Holat: {status_icon}"
        )
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Bajarildi", callback_data=f"todo_done:{t['id']}"),
                InlineKeyboardButton("❌ Bajarilmadi", callback_data=f"todo_fail:{t['id']}"),
                InlineKeyboardButton("🗑 O'chirish", callback_data=f"todo_del:{t['id']}"),
            ]
        ])
        await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=keyboard)


async def add_reminder_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"

    if len(context.args) < 2:
        await update.message.reply_text(
            f"{name}, format: `/eslat <sana> [HH:MM] <matn>`\n"
            "• Bugun uchun aniq vaqt: `/eslat bugun 17:00 Dars qilish`\n"
            "• Ertaga yoki keyingi kunga: `/eslat ertaga Ustoz bilan uchrashuv`",
            parse_mode="Markdown",
        )
        return

    date_str = parse_date_token(context.args[0])
    if not date_str:
        await update.message.reply_text(
            f"{name}, sanani to'g'ri kiriting (masalan: `bugun`, `ertaga`, `15.12.2026` yoki `2026-12-15`).",
            parse_mode="Markdown",
        )
        return

    rest = context.args[1:]
    time_str = None
    try:
        datetime.strptime(rest[0], "%H:%M")
        time_str = rest[0]
        title = " ".join(rest[1:])
    except ValueError:
        title = " ".join(rest)

    if not title:
        await update.message.reply_text(f"{name}, eslatma matnini ham yozing.")
        return

    today_str = datetime.now().strftime("%Y-%m-%d")
    is_today_timed = (date_str == today_str and time_str is not None)

    rem = {
        "id": gen_id(),
        "title": title,
        "date": date_str,
        "time": time_str,
        "is_today_timed": is_today_timed,
        "status": "pending",
        "last_alert": None,
        "exact_sent": False,
    }
    u["reminders"].append(rem)
    save_data(store)

    if is_today_timed:
        info = f"Bugun soat *{time_str}* da aynan o'sha vaqtda eslataman."
    else:
        info = "Bajarildi yoki Bekor qilindi tugmasini bosmaguningizcha *har 2 soatda* eslatib turaman."

    await update.message.reply_text(
        f"🔔 *{name}*, eslatma saqlandi!\n"
        f"• Sana: *{date_str}*" + (f" ({time_str})" if time_str else "") + "\n"
        f"• Matn: {title}\n"
        f"• Tartib: {info}",
        parse_mode="Markdown",
    )


async def list_reminders_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"

    active = [r for r in u["reminders"] if r["status"] == "pending"]
    if not active:
        await update.message.reply_text(f"{name}, hozircha faol eslatmalar yo'q.")
        return

    for r in active:
        when_str = f"{r['date']}" + (f" {r['time']}" if r["time"] else "")
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Bajarildi", callback_data=f"rem_done:{r['id']}"),
                InlineKeyboardButton("🚫 Bekor qilindi", callback_data=f"rem_cancel:{r['id']}"),
            ]
        ])
        await update.message.reply_text(
            f"🔔 *{r['title']}*\n📅 Vaqt: `{when_str}`",
            parse_mode="Markdown",
            reply_markup=keyboard,
        )


def compute_and_record_summary(u: dict, period: str, remove_evaluated: bool = True) -> str | None:
    name = u["name"] or "Foydalanuvchi"
    matching = [t for t in u["todos"] if t["period"] == period]
    if not matching:
        return None

    total = len(matching)
    completed = sum(1 for t in matching if t["done"] is True)
    failed = sum(1 for t in matching if t["done"] is False or t["done"] is None)
    percent = round((completed / total) * 100, 1)

    prev_percent = u["history"].get(period)
    if prev_percent is None:
        diff_line = "• Oldingi natija bilan taqqoslash: *Birinchi ko'rsatkich (oldingi ma'lumot yo'q)*"
    else:
        diff = round(percent - prev_percent, 1)
        if diff > 0:
            diff_line = f"• Oldingi *{period_label(period).lower()}* to-do listga nisbatan: *+{diff}% oshdi* 📈 (oldingisi: {prev_percent}%)"
        elif diff < 0:
            diff_line = f"• Oldingi *{period_label(period).lower()}* to-do listga nisbatan: *{diff}% kamaydi* 📉 (oldingisi: {prev_percent}%)"
        else:
            diff_line = f"• Oldingi *{period_label(period).lower()}* to-do listga nisbatan: *o'zgarmadi (0%)* ➖ ({prev_percent}%)"

    u["history"][period] = percent
    if remove_evaluated:
        u["todos"] = [t for t in u["todos"] if t["period"] != period]

    return (
        f"📊 *{name}*, *{period_label(period)}* To-Do yakuniy hisoboti:\n"
        f"• Jami rejalar: *{total}*\n"
        f"• Bajarilgani: *{completed}* | Bajarilmagani: *{failed}*\n"
        f"• Bajarilish ko'rsatkichi: *{percent}%*\n"
        f"{diff_line}"
    )


async def summary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"

    if not context.args:
        await update.message.reply_text(
            f"{name}, toifani kiriting: `/yakun kunlik`, `/yakun haftalik`, `/yakun oylik` yoki `/yakun yillik`",
            parse_mode="Markdown",
        )
        return

    period = parse_period_arg(context.args[0])
    if not period:
        await update.message.reply_text(f"{name}, noto'g'ri toifa. `kunlik`, `haftalik`, `oylik` yoki `yillik` yozing.")
        return

    report = compute_and_record_summary(u, period, remove_evaluated=False)
    save_data(store)
    if not report:
        await update.message.reply_text(f"{name}, *{period_label(period)}* toifasida hozircha rejalar yo'q.", parse_mode="Markdown")
        return

    await update.message.reply_text(report, parse_mode="Markdown")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat.id
    u = get_user(chat_id)
    name = u["name"] or "Foydalanuvchi"
    data_str = query.data or ""

    if ":" not in data_str:
        return
    action, raw_id = data_str.split(":", 1)
    try:
        item_id = int(raw_id)
    except ValueError:
        return

    if action in ("todo_done", "todo_fail", "todo_del"):
        target = next((t for t in u["todos"] if t["id"] == item_id), None)
        if not target:
            await query.edit_message_text(f"{name}, bu reja allaqachon o'chirilgan yoki yakunlangan.")
            return

        if action == "todo_done":
            target["done"] = True
            save_data(store)
            await query.edit_message_text(
                f"✅ *{name}*, bajarildi deb belgilandi!\n📌 {target['title']} (`{target['due_date']}`)",
                parse_mode="Markdown",
            )
        elif action == "todo_fail":
            target["done"] = False
            save_data(store)
            await query.edit_message_text(
                f"❌ *{name}*, bajarilmadi deb belgilandi.\n📌 {target['title']} (`{target['due_date']}`)",
                parse_mode="Markdown",
            )
        elif action == "todo_del":
            u["todos"].remove(target)
            save_data(store)
            await query.edit_message_text(
                f"🗑 *{name}*, reja o'chirildi: *{target['title']}*",
                parse_mode="Markdown",
            )

    elif action in ("rem_done", "rem_cancel"):
        rem = next((r for r in u["reminders"] if r["id"] == item_id), None)
        if not rem:
            await query.edit_message_text(f"{name}, bu eslatma allaqachon yopilgan.")
            return

        if action == "rem_done":
            rem["status"] = "done"
            save_data(store)
            await query.edit_message_text(
                f"✅ *{name}*, eslatma *Bajarildi* deb belgilandi: *{rem['title']}*",
                parse_mode="Markdown",
            )
        elif action == "rem_cancel":
            rem["status"] = "cancelled"
            save_data(store)
            await query.edit_message_text(
                f"🚫 *{name}*, eslatma *Bekor qilindi*: *{rem['title']}*",
                parse_mode="Markdown",
            )


def should_send_motivation(period: str, last_nudge_str: str | None, now: datetime) -> bool:
    if not last_nudge_str:
        return True
    last_dt = datetime.fromisoformat(last_nudge_str)
    elapsed = now - last_dt
    if period == "daily":
        return elapsed >= timedelta(hours=2, minutes=30)  # taxminan har 2-3 soatda
    if period == "weekly":
        return elapsed >= timedelta(hours=24)             # har kuni
    if period == "monthly":
        return elapsed >= timedelta(days=3, hours=12)     # haftada 2 marta
    if period == "yearly":
        return elapsed >= timedelta(days=30)              # har oy
    return False


async def background_scheduler(app):
    while True:
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        now_hm = now.strftime("%H:%M")
        changed = False

        for chat_key, u in list(store.get("users", {}).items()):
            chat_id = int(chat_key)
            name = u.get("name") or "Foydalanuvchi"

            # 1. Eslatmalarni tekshirish
            for rem in u.get("reminders", []):
                if rem.get("status") != "pending":
                    continue

                # Bugungi kun uchun aniq soat belgilangan bo'lsa -> aynan o'sha vaqtda
                if rem.get("is_today_timed") and rem.get("date") == today_str:
                    if rem.get("time") == now_hm and not rem.get("exact_sent"):
                        rem["exact_sent"] = True
                        changed = True
                        keyboard = InlineKeyboardMarkup([
                            [
                                InlineKeyboardButton("✅ Bajarildi", callback_data=f"rem_done:{rem['id']}"),
                                InlineKeyboardButton("🚫 Bekor qilindi", callback_data=f"rem_cancel:{rem['id']}"),
                            ]
                        ])
                        await app.bot.send_message(
                            chat_id=chat_id,
                            text=f"⏰ *{name}*, eslatma vaqti bo'ldi!\n\n📌 *{rem['title']}* ({rem['time']})",
                            parse_mode="Markdown",
                            reply_markup=keyboard,
                        )

                # Ertaga yoki undan keyingi kunlar uchun eslatma -> har 2 soatda (tugma bosilguncha)
                elif rem.get("date") and rem["date"] > today_str:
                    last_alert = rem.get("last_alert")
                    due_for_alert = (
                        last_alert is None
                        or (now - datetime.fromisoformat(last_alert)) >= timedelta(hours=2)
                    )
                    if due_for_alert:
                        rem["last_alert"] = now.isoformat()
                        changed = True
                        keyboard = InlineKeyboardMarkup([
                            [
                                InlineKeyboardButton("✅ Bajarildi", callback_data=f"rem_done:{rem['id']}"),
                                InlineKeyboardButton("🚫 Bekor qilindi", callback_data=f"rem_cancel:{rem['id']}"),
                            ]
                        ])
                        await app.bot.send_message(
                            chat_id=chat_id,
                            text=(
                                f"🔔 *{name}*, *({rem['date']})* sanasi uchun rejalashtirgan "
                                f"*{rem['title']}* eslatmangiz bor!\n"
                                "Holatini belgilang:"
                            ),
                            parse_mode="Markdown",
                            reply_markup=keyboard,
                        )

            # 2. To-Do ruhlantiruvchi xabarlar va muddati tugagan to-do hisobotlari
            for period in ("daily", "weekly", "monthly", "yearly"):
                period_items = [t for t in u.get("todos", []) if t["period"] == period and t["done"] is None]
                if period_items:
                    # Ruhlantirish xabari
                    if any(should_send_motivation(period, t.get("last_nudge"), now) for t in period_items):
                        quote = random.choice(MOTIVATION_MESSAGES).format(name=name)
                        for t in period_items:
                            t["last_nudge"] = now.isoformat()
                        changed = True
                        await app.bot.send_message(
                            chat_id=chat_id,
                            text=f"💪 *{period_label(period)} reja ({name}):*\n{quote}",
                            parse_mode="Markdown",
                        )

                # Muddati o'tgan to-do listni tekshirish (kun oxiri / muddat tugashi)
                expired_group = [t for t in u.get("todos", []) if t["period"] == period and t["due_date"] < today_str]
                if expired_group:
                    report = compute_and_record_summary(u, period, remove_evaluated=True)
                    changed = True
                    if report:
                        await app.bot.send_message(
                            chat_id=chat_id,
                            text=report,
                            parse_mode="Markdown",
                        )

        if changed:
            save_data(store)

        await asyncio.sleep(20)


async def post_init(app):
    asyncio.create_task(background_scheduler(app))


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ism", change_name_cmd))
    app.add_handler(CommandHandler("todo", add_todo))
    app.add_handler(CommandHandler("todos", list_todos))
    app.add_handler(CommandHandler("eslat", add_reminder_cmd))
    app.add_handler(CommandHandler("eslatmalar", list_reminders_cmd))
    app.add_handler(CommandHandler("yakun", summary_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))

    print("RejaLi bot (to'liq funksiyali) ishga tushdi...")
    app.run_polling()


if __name__ == "__main__":
    main()
