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


@web.get("/")
def health():
    return "DETAILING CLIENT FINDER is running", 200


@web.get("/health")
def health_check():
    return {"status": "ok"}, 200


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("🔎 Как искать студии", callback_data="search")],
        [InlineKeyboardButton("ℹ️ О проекте", callback_data="about")],
    ]
    text = (
        "Привет! Это DETAILING CLIENT FINDER.\n\n"
        "Система помогает находить детейлинг-студии в России, "
        "которым может подойти создание или адаптация сайта.\n\n"
        "На первом этапе бот — управляющая точка проекта. "
        "Поиск и проверку потенциальных клиентов будем подключать отдельно."
    )
    await update.effective_message.reply_text(
        text, reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "/start — открыть главное меню\n"
        "/help — помощь"
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "search":
        text = (
            "🔎 Поиск потенциальных клиентов\n\n"
            "Целевая аудитория: детейлинг-студии России.\n"
            "Предложение: разработка или адаптация сайта под конкретную студию.\n\n"
            "Следующим этапом подключим сбор открытых данных и проверку "
            "каждой студии перед добавлением в список потенциальных клиентов."
        )
    else:
        text = (
            "DETAILING CLIENT FINDER — помощник для поиска потенциальных "
            "заказчиков на сайты для детейлинг-студий.\n\n"
            "Бот не рассылает сообщения незнакомым людям автоматически. "
            "Контакты и персональные предложения будут готовиться для проверки."
        )

    await query.edit_message_text(text)


def run_web():
    port = int(os.environ.get("PORT", "10000"))
    web.run(host="0.0.0.0", port=port)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN in Render Environment Variables")

    # Python 3.14 no longer creates a default event loop automatically.
    # Create and install one before python-telegram-bot starts polling.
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
