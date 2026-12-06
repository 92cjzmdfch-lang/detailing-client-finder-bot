import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request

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

# Curated starter list. These records are not refreshed automatically.
KRASNODAR_LEADS = [
    {"name": "Jam Car Studio", "address": "Краснодар, ул. Старокубанская, 98", "phone": "+7 861 204-40-26", "website": None, "note": "Сайт пока не подтверждён; проверить вручную.", "source": "Стартовый открытый каталог"},
    {"name": "Miart Detailing", "address": "Краснодар, ул. Северная, 147", "phone": "+7 918 371-80-00", "website": None, "note": "Сайт пока не подтверждён; проверить вручную.", "source": "Стартовый открытый каталог"},
    {"name": "AutoSfera", "address": "Краснодар, ул. им. Братьев Игнатовых, 60", "phone": "+7 995 003-99-33", "website": None, "note": "Проверить наличие собственного сайта и актуальность контактов.", "source": "Стартовый открытый каталог"},
    {"name": "GOODWOOD", "address": "Краснодар, ул. им. Братьев Игнатовых, 182", "phone": "+7 938 504-44-40", "website": None, "note": "Проверить, есть ли отдельный сайт студии.", "source": "Стартовый открытый каталог"},
    {"name": "Estet Detailing", "address": "Краснодар, ул. Красных Партизан, 4/3", "phone": "+7 989 808-30-28", "website": "https://estetdetailing.ru/", "note": "Сайт найден; возможный интерес — только после ручной оценки.", "source": "Стартовый открытый каталог"},
    {"name": "Magnetic", "address": "Краснодар, ул. Щорса, 50/1к1", "phone": "+7 999 639-55-33", "website": "https://magnetic-krd.ru/", "note": "Сайт найден; контакты стоит перепроверить.", "source": "Стартовый открытый каталог"},
    {"name": "Pride Detailing", "address": "Краснодар, ул. Северная, 135/1", "phone": "+7 993 444-44-47", "website": "https://detailing-krasnodar.ru/", "note": "Сайт найден; перед предложением нужна ручная оценка.", "source": "Стартовый открытый каталог"},
    {"name": "SYNDICATE", "address": "Краснодар, 2-й Лиговский проезд, 1", "phone": "+7 989 828-88-18", "website": "https://syndicatedetailing.ru/", "note": "Сайт найден; требуется ручная оценка.", "source": "Стартовый открытый каталог"},
    {"name": "GZ STUDIO", "address": "Краснодар, ул. Переяславская, 60", "phone": "+7 995 321-20-00", "website": "https://gz-studio.ru/", "note": "Сайт найден; проверить мобильную версию и запись.", "source": "Стартовый открытый каталог"},
    {"name": "062 Detailing", "address": "Краснодар, ул. Темрюкская, 28", "phone": "+7 918 118-55-32", "website": "https://062dtl.ru/", "note": "Сайт найден; требуется ручная оценка.", "source": "Стартовый открытый каталог"},
]

# Results from the latest on-demand OpenStreetMap search; kept in process memory.
LIVE_LEADS = []
LAST_REFRESH = 0.0
REFRESH_COOLDOWN_SECONDS = 120
KRASNODAR_BBOX = "45.00,38.80,45.15,39.15"


@web.get("/")
def health():
    return "DETAILING CLIENT FINDER is running", 200


@web.get("/health")
def health_check():
    return {"status": "ok"}, 200


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Обновить список студий", callback_data="refresh:krd")],
        [InlineKeyboardButton("📍 Стартовый каталог Краснодара", callback_data="krd:0")],
        [InlineKeyboardButton("🔎 Как работает поиск", callback_data="search")],
        [InlineKeyboardButton("ℹ️ О проекте", callback_data="about")],
    ])


def fetch_osm_studios():
    """Fetch currently mapped detailing-related businesses in the Krasnodar area."""
    query = f"""
    [out:json][timeout:25];
    (
      nwr["name"~"детейл|детейлинг|detailing|оклейк|автостуд|автомойк|мойк|pdr|вмятин",i]({KRASNODAR_BBOX});
      nwr["amenity"="car_wash"]({KRASNODAR_BBOX});
    );
    out center tags;
    """
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]
    payload = None
    errors = []
    for endpoint in endpoints:
        request = urllib.request.Request(
            endpoint,
            data=urllib.parse.urlencode({"data": query}).encode("utf-8"),
            headers={
                "User-Agent": "DetailingClientFinder/1.0 (on-demand public business directory lookup)",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except Exception as exc:
            logger.warning("OpenStreetMap endpoint failed (%s): %s", endpoint, exc)
            errors.append(f"{endpoint}: {exc}")
    if payload is None:
        raise RuntimeError("All OpenStreetMap endpoints failed: " + " | ".join(errors))

    leads = []
    seen = set()
    for element in payload.get("elements", []):
        tags = element.get("tags", {})
        name = tags.get("name")
        if not name:
            continue
        unique_id = (element.get("type"), element.get("id"))
        if unique_id in seen:
            continue
        seen.add(unique_id)

        street = tags.get("addr:street", "")
        house = tags.get("addr:housenumber", "")
        address = " ".join(part for part in [street, house] if part)
        if address:
            address = "Краснодар, " + address
        else:
            center = element.get("center", {})
            lat = element.get("lat", center.get("lat"))
            lon = element.get("lon", center.get("lon"))
            address = "Адрес не указан в OpenStreetMap"
            if lat is not None and lon is not None:
                address += f" (координаты: {lat}, {lon})"

        phone = (
            tags.get("contact:phone")
            or tags.get("phone")
            or tags.get("contact:mobile")
            or "Телефон не указан в OpenStreetMap"
        )
        website = (
            tags.get("contact:website")
            or tags.get("website")
            or None
        )
        if website and not website.startswith(("http://", "https://")):
            website = "https://" + website

        leads.append({
            "name": name,
            "address": address,
            "phone": phone,
            "website": website,
            "note": "Новая запись из OpenStreetMap. Проверить актуальность и профиль компании вручную.",
            "source": f"OpenStreetMap ({element.get('type')} {element.get('id')})",
        })

    leads.sort(key=lambda item: item["name"].casefold())
    return leads[:30]


DIRECTORY_DOMAINS = {
    "2gis.ru", "yandex.ru", "maps.yandex.ru", "google.com", "google.ru",
    "vk.com", "instagram.com", "facebook.com", "t.me", "telegram.me",
    "zoon.ru", "yell.ru", "avito.ru", "youtube.com", "dzen.ru",
    "yandex.com", "maps.google.com"
}


def is_directory_or_social(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == domain or host.endswith("." + domain) for domain in DIRECTORY_DOMAINS)


def tavily_search(query):
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        raise RuntimeError("TAVILY_API_KEY is not configured")
    payload = {
        "api_key": api_key,
        "query": query,
        "search_depth": "basic",
        "max_results": 6,
        "include_answer": False,
    }
    request = urllib.request.Request(
        "https://api.tavily.com/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8")).get("results", [])


def check_business_website(lead):
    known_site = lead.get("website")
    if known_site:
        return {
            "status": "Сайт указан в OpenStreetMap",
            "website": known_site,
            "evidence": "Адрес сайта присутствует в OpenStreetMap; принадлежность компании стоит перепроверить.",
        }

    query_parts = [lead["name"], "Краснодар"]
    phone = lead.get("phone", "")
    if phone and "не указан" not in phone.lower():
        query_parts.append(phone)
    results = tavily_search(" ".join(query_parts) + " официальный сайт")
    candidates = []
    directory_hits = []
    name_tokens = [x.lower() for x in re.findall(r"[a-zа-я0-9]+", lead["name"]) if len(x) > 2]

    for item in results:
        url = item.get("url", "")
        if not url:
            continue
        title = item.get("title", "")
        content = item.get("content", "")
        combined = (title + " " + content).lower()
        if is_directory_or_social(url):
            directory_hits.append(url)
            continue
        name_match = any(token in combined for token in name_tokens)
        phone_digits = re.sub(r"\D", "", phone)
        result_digits = re.sub(r"\D", "", combined)
        phone_match = len(phone_digits) >= 7 and phone_digits[-7:] in result_digits
        if name_match or phone_match:
            candidates.append(url)

    if candidates:
        unique = list(dict.fromkeys(candidates))
        return {
            "status": "Возможный собственный сайт найден",
            "website": unique[0],
            "evidence": "Поиск нашёл домен с совпадением по названию или телефону. Нужна ручная проверка.",
        }
    if directory_hits:
        return {
            "status": "Собственный сайт не найден",
            "website": None,
            "evidence": "В результатах обнаружены только каталоги/соцсети; отдельный сайт не найден в проверенных результатах.",
        }
    return {
        "status": "Собственный сайт не найден",
        "website": None,
        "evidence": "Отдельный сайт не найден в результатах поисковой проверки. Это не доказывает его отсутствие.",
    }


def enrich_leads_with_website_check(leads):
    checked = []
    # Ограничиваем число запросов за одно нажатие, чтобы не расходовать кредиты без необходимости.
    for lead in leads[:12]:
        item = dict(lead)
        try:
            result = check_business_website(item)
            item["site_status"] = result["status"]
            item["website"] = result["website"]
            item["site_evidence"] = result["evidence"]
        except Exception as exc:
            logger.warning("Website check failed for %s: %s", item.get("name"), exc)
            item["site_status"] = "Проверить вручную"
            item["site_evidence"] = "Поисковая проверка не завершилась; сайт не считается отсутствующим."
        checked.append(item)
    for lead in leads[12:]:
        item = dict(lead)
        item["site_status"] = "Проверить вручную"
        item["site_evidence"] = "Не проверено в этом обновлении."
        checked.append(item)
    return checked


def lead_text(leads, index, title):
    lead = leads[index]
    website = lead["website"] or "Не найден в проверенных результатах"
    site_status = lead.get("site_status", "Проверить вручную")
    site_evidence = lead.get("site_evidence", lead["note"])
    return (
        f"📍 {title} — карточка {index + 1}/{len(leads)}\n\n"
        f"🏢 {lead['name']}\n"
        f"📌 {lead['address']}\n"
        f"☎️ {lead['phone']}\n"
        f"🌐 Сайт: {website}\n"
        f"🔎 Проверка: {site_status}\n"
        f"🧾 Основание: {site_evidence}\n\n"
        f"📝 {lead['note']}\n\n"
        f"Источник: {lead['source']}\n"
        "Статус: кандидат требует ручной проверки. Отсутствие сайта в источнике "
        "не доказывает, что у компании нет сайта."
    )


def pager_keyboard(index, total, prefix, back_callback):
    buttons = []
    if index > 0:
        buttons.append(InlineKeyboardButton("⬅️ Назад", callback_data=f"{prefix}:{index - 1}"))
    if index < total - 1:
        buttons.append(InlineKeyboardButton("Далее ➡️", callback_data=f"{prefix}:{index + 1}"))
    rows = [buttons] if buttons else []
    rows.append([InlineKeyboardButton("📋 К списку / меню", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)


def starter_list_text():
    lines = ["📍 СТАРТОВЫЙ КАТАЛОГ — КРАСНОДАР", ""]
    for i, lead in enumerate(KRASNODAR_LEADS, start=1):
        status = "сайт указан" if lead["website"] else "сайт не подтверждён"
        lines.append(f"{i}. {lead['name']} — {status}")
    return "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "Привет! Это DETAILING CLIENT FINDER.\n\n"
        "Ищем детейлинг-студии, которым может подойти создание или улучшение сайта. "
        "Начинаем с Краснодара.\n\n"
        "Кнопка обновления выполняет новый поиск по открытой карте OpenStreetMap. "
        "Покрытие карты неполное, поэтому результаты нужно проверять."
    )
    await update.effective_message.reply_text(text, reply_markup=main_menu())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("/start — главное меню\n/help — помощь")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global LIVE_LEADS, LAST_REFRESH
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "refresh:krd":
        now = time.time()
        if now - LAST_REFRESH < REFRESH_COOLDOWN_SECONDS and LIVE_LEADS:
            await query.edit_message_text(
                f"Недавнее обновление уже получено: найдено записей — {len(LIVE_LEADS)}. "
                "Чтобы не перегружать открытый источник, повторный запрос доступен через 2 минуты.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📋 Показать результаты", callback_data="live:list")],
                    [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
                ]),
            )
            return

        await query.edit_message_text("🔄 Ищу новые записи в открытой карте Краснодара. Обычно это занимает несколько секунд…")
        try:
            results = await asyncio.to_thread(fetch_osm_studios)
            results = await asyncio.to_thread(enrich_leads_with_website_check, results)
            LIVE_LEADS = results
            LAST_REFRESH = time.time()
        except Exception:
            logger.exception("Refresh failed during OSM/Tavily lookup")
            await query.edit_message_text(
                "Не удалось обновить список. Проверь Logs в Render: там указано, какой внешний источник недоступен. "
                "Попробуй позже или открой стартовый каталог.",
                reply_markup=main_menu(),
            )
            return

        if not LIVE_LEADS:
            await query.edit_message_text(
                "По текущим тегам в OpenStreetMap не нашлось подходящих записей. "
                "Это не означает, что в Краснодаре нет студий: не все компании отмечены на карте.",
                reply_markup=main_menu(),
            )
            return

        await query.edit_message_text(
            f"✅ Обновление завершено. Найдено записей: {len(LIVE_LEADS)}.\n\n"
            "Это новые результаты из OpenStreetMap, а не полный список рынка. "
            "Открой карточки и проверь данные перед использованием.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 Показать результаты", callback_data="live:list")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
            ]),
        )
        return

    if data == "live:list":
        if not LIVE_LEADS:
            await query.edit_message_text("Сначала нажми «Обновить список студий».", reply_markup=main_menu())
            return
        lines = ["🔄 РЕЗУЛЬТАТЫ ПОСЛЕДНЕГО ПОИСКА — КРАСНОДАР", ""]
        for i, lead in enumerate(LIVE_LEADS, start=1):
            lines.append(f"{i}. {lead['name']}")
        await query.edit_message_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Открыть первую карточку", callback_data="live:0")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
            ]),
        )
        return

    if data.startswith("live:"):
        try:
            index = int(data.split(":", 1)[1])
        except ValueError:
            index = -1
        if 0 <= index < len(LIVE_LEADS):
            await query.edit_message_text(
                lead_text(LIVE_LEADS, index, "ПОИСК — КРАСНОДАР"),
                reply_markup=pager_keyboard(index, len(LIVE_LEADS), "live", "live:list"),
            )
        else:
            await query.edit_message_text("Карточка не найдена. Выполни обновление ещё раз.", reply_markup=main_menu())
        return

    if data.startswith("krd:"):
        value = data.split(":", 1)[1]
        if value == "list":
            await query.edit_message_text(
                starter_list_text(),
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Открыть первую карточку", callback_data="krd:0")],
                    [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
                ]),
            )
            return
        try:
            index = int(value)
        except ValueError:
            index = -1
        if 0 <= index < len(KRASNODAR_LEADS):
            await query.edit_message_text(
                lead_text(KRASNODAR_LEADS, index, "СТАРТОВЫЙ КАТАЛОГ"),
                reply_markup=pager_keyboard(index, len(KRASNODAR_LEADS), "krd", "krd:list"),
            )
        else:
            await query.edit_message_text("Карточка не найдена. Нажми /start.", reply_markup=main_menu())
        return

    if data == "home":
        await query.edit_message_text("Главное меню DETAILING CLIENT FINDER", reply_markup=main_menu())
    elif data == "search":
        await query.edit_message_text(
            "🔎 Поиск выполняется по кнопке через открытые данные OpenStreetMap. "
            "Карта может содержать не все студии и не всегда содержит телефоны и сайты. "
            "Каждую найденную организацию нужно проверить вручную.",
            reply_markup=main_menu(),
        )
    elif data == "about":
        await query.edit_message_text(
            "DETAILING CLIENT FINDER помогает искать потенциальных заказчиков "
            "на разработку и адаптацию сайтов для детейлинг-студий. "
            "Бот показывает открытые бизнес-данные и не рассылает сообщения автоматически.",
            reply_markup=main_menu(),
        )


def run_web():
    port = int(os.environ.get("PORT", "10000"))
    web.run(host="0.0.0.0", port=port)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN in Render Environment Variables")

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
