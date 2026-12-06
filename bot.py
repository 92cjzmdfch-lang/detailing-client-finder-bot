import asyncio
import logging
import os
import threading

from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

web = Flask(__name__)

# Public business details gathered from open business listings and company websites.
# "Website not confirmed" means it was not verified during this initial check,
# not that the business definitely has no website.
KRASNODAR_LEADS = [
    {
        "name": "Jam Car Studio",
        "address": "Краснодар, ул. Старокубанская, 98",
        "phone": "+7 861 204-40-26",
        "website": None,
        "note": "Сайт пока не подтверждён. Проверить наличие собственного сайта и актуальность контактов.",
        "source": "Открытая карточка организации",
    },
    {
        "name": "Miart Detailing",
        "address": "Краснодар, ул. Северная, 147",
        "phone": "+7 918 371-80-00",
        "website": None,
        "note": "Сайт пока не подтверждён. Проверить наличие собственного сайта и актуальность контактов.",
        "source": "Открытая карточка организации",
    },
    {
        "name": "AutoSfera",
        "address": "Краснодар, ул. им. Братьев Игнатовых, 60",
        "phone": "+7 995 003-99-33",
        "website": None,
        "note": "Сайт пока не подтверждён. Нужно проверить профиль и контакты перед обращением.",
        "source": "Открытая карточка организации",
    },
    {
        "name": "GOODWOOD",
        "address": "Краснодар, ул. им. Братьев Игнатовых, 182",
        "phone": "+7 938 504-44-40",
        "website": None,
        "note": "Сайт пока не подтверждён. Проверить, есть ли отдельный сайт студии.",
        "source": "Открытая карточка организации",
    },
    {
        "name": "Estet Detailing",
        "address": "Краснодар, ул. Красных Партизан, 4/3",
        "phone": "+7 989 808-30-28",
        "website": "https://estetdetailing.ru/",
        "note": "Сайт найден. Возможный интерес — обновление структуры, портфолио и конверсионных блоков; требуется ручная оценка.",
        "source": "Открытая карточка организации и сайт",
    },
    {
        "name": "Magnetic",
        "address": "Краснодар, ул. Щорса, 50/1к1",
        "phone": "+7 999 639-55-33",
        "website": "https://magnetic-krd.ru/",
        "note": "Сайт найден. Возможный интерес — улучшение сайта; телефон стоит перепроверить перед контактом.",
        "source": "Официальный сайт студии",
    },
    {
        "name": "Pride Detailing",
        "address": "Краснодар, ул. Северная, 135/1",
        "phone": "+7 993 444-44-47",
        "website": "https://detailing-krasnodar.ru/",
        "note": "Сайт найден. Можно оценить качество подачи услуг и предложить конкретные улучшения, если они действительно нужны.",
        "source": "Официальный сайт студии",
    },
    {
        "name": "SYNDICATE",
        "address": "Краснодар, 2-й Лиговский проезд, 1",
        "phone": "+7 989 828-88-18",
        "website": "https://syndicatedetailing.ru/",
        "note": "Сайт найден. Перед предложением нужна ручная оценка: у студии уже есть развитое онлайн-представительство.",
        "source": "Официальный сайт студии",
    },
    {
        "name": "GZ STUDIO",
        "address": "Краснодар, ул. Переяславская, 60",
        "phone": "+7 995 321-20-00",
        "website": "https://gz-studio.ru/",
        "note": "Сайт найден. Проверить мобильную версию и удобство записи, прежде чем готовить предложение.",
        "source": "Официальный сайт студии",
    },
    {
        "name": "062 Detailing",
        "address": "Краснодар, ул. Темрюкская, 28",
        "phone": "+7 918 118-55-32",
        "website": "https://062dtl.ru/",
        "note": "Сайт найден. Студия уже использует онлайн-запись; возможный интерес — только после конкретного аудита.",
        "source": "Официальный сайт студии",
    },
]


@web.get("/")
def health():
    return "DETAILING CLIENT FINDER is running", 200


@web.get("/health")
def health_check():
    return {"status": "ok"}, 200


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📍 Найти студии в Краснодаре", callback_data="krd:0")],
        [InlineKeyboardButton("🔎 Как искать студии", callback_data="search")],
        [InlineKeyboardButton("ℹ️ О проекте", callback_data="about")],
    ])


def lead_keyboard(index):
    buttons = []
    if index > 0:
        buttons.append(InlineKeyboardButton("⬅️ Назад", callback_data=f"krd:{index - 1}"))
    if index < len(KRASNODAR_LEADS) - 1:
        buttons.append(InlineKeyboardButton("Далее ➡️", callback_data=f"krd:{index + 1}"))
    rows = [buttons] if buttons else []
    rows.append([InlineKeyboardButton("📋 К списку / меню", callback_data="krd:list")])
    return InlineKeyboardMarkup(rows)


def lead_text(index):
    lead = KRASNODAR_LEADS[index]
    website = lead["website"] or "Не удалось подтвердить при первичной проверке"
    return (
        f"📍 КРАСНОДАР — потенциальный клиент {index + 1}/{len(KRASNODAR_LEADS)}\n\n"
        f"🏢 {lead['name']}\n"
        f"📌 {lead['address']}\n"
        f"☎️ {lead['phone']}\n"
        f"🌐 Сайт: {website}\n\n"
        f"📝 Предварительная заметка: {lead['note']}\n\n"
        f"Источник: {lead['source']}\n"
        "Статус: требует ручной проверки. Наличие сайта или контакта само по себе "
        "не означает, что компании нужен новый сайт."
    )


def lead_list_text():
    lines = ["📍 ДЕТЕЙЛИНГ-СТУДИИ КРАСНОДАРА", ""]
    for i, lead in enumerate(KRASNODAR_LEADS, start=1):
        website_status = "сайт найден" if lead["website"] else "сайт не подтверждён"
        lines.append(f"{i}. {lead['name']} — {website_status}")
    lines.append("")
    lines.append("Нажми «Открыть первую карточку», чтобы просмотреть контакты и заметки.")
    return "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "Привет! Это DETAILING CLIENT FINDER.\n\n"
        "Ищем детейлинг-студии, которым может подойти создание или улучшение сайта. "
        "Начинаем с Краснодара.\n\n"
        "Каталог содержит открытые бизнес-контакты и требует ручной проверки."
    )
    await update.effective_message.reply_text(text, reply_markup=main_menu())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "/start — открыть главное меню\n"
        "/help — помощь"
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data.startswith("krd:"):
        value = data.split(":", 1)[1]
        if value == "list":
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("Открыть первую карточку", callback_data="krd:0")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
            ])
            await query.edit_message_text(lead_list_text(), reply_markup=keyboard)
            return
        try:
            index = int(value)
        except ValueError:
            await query.edit_message_text("Не удалось открыть карточку. Нажми /start.")
            return
        if 0 <= index < len(KRASNODAR_LEADS):
            await query.edit_message_text(lead_text(index), reply_markup=lead_keyboard(index))
        else:
            await query.edit_message_text("Карточка не найдена. Нажми /start.")
        return

    if data == "home":
        await query.edit_message_text("Главное меню DETAILING CLIENT FINDER", reply_markup=main_menu())
    elif data == "search":
        await query.edit_message_text(
            "🔎 Поиск потенциальных клиентов\n\n"
            "Целевая аудитория: детейлинг-студии России. Сейчас доступен стартовый "
            "каталог Краснодара. Следующий этап — подключить регулярный поиск и "
            "проверку новых открытых источников.\n\n"
            "Контакты нужно проверять перед обращением; бот не рассылает сообщения автоматически.",
            reply_markup=main_menu(),
        )
    elif data == "about":
        await query.edit_message_text(
            "DETAILING CLIENT FINDER помогает искать потенциальных заказчиков "
            "на разработку и адаптацию сайтов для детейлинг-студий. "
            "Мы используем открытые бизнес-данные и проверяем кандидатов вручную.",
            reply_markup=main_menu(),
        )


def run_web():
    port = int(os.environ.get("PORT", "10000"))
    web.run(host="0.0.0.0", port=port)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN in Render Environment Variables")

    # Python 3.14 no longer creates a default event loop automatically.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    threading.Thread(target=run_web, daemon=True).start()

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
