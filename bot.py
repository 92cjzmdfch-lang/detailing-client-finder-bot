import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from flask import Flask, request, jsonify, make_response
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
DEMO_SITE_URL = "https://detailing-studio-demo.onrender.com"
PROPOSAL_TEXT = (
    "Здравствуйте!\n\n"
    "Мы занимаемся графикой и созданием сайтов под автобизнес: детейлинг-студии, "
    "автомойки, PDR-мастерские и другие автомобильные направления.\n\n"
    "Можем разработать для вас индивидуальное решение с современным дизайном, "
    "презентацией услуг, фотографиями работ, ценами и удобной формой записи клиентов.\n\n"
    "Посмотрите пример сайта:\n" + DEMO_SITE_URL + "\n\n"
    "Если вам интересно, подготовим индивидуальное предложение с концепцией дизайна "
    "и стоимостью работ.\n\n"
    "Будем рады сотрудничеству!"
)


@web.get("/")
def health():
    return "DETAILING CLIENT FINDER is running", 200


@web.get("/health")
def health_check():
    return {"status": "ok"}, 200

SITE_LEAD_RATE = {}

@web.route("/site-lead", methods=["POST", "OPTIONS"])
def receive_site_lead():
    origin = request.headers.get("Origin", "")
    allowed_origin = "https://detailing-studio-demo.onrender.com"
    if request.method == "OPTIONS":
        response = make_response("", 204)
        response.headers["Access-Control-Allow-Origin"] = allowed_origin
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Vary"] = "Origin"
        return response
    if origin != allowed_origin:
        return jsonify({"ok": False, "error": "origin_not_allowed"}), 403

    now = time.time()
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown").split(",")[0].strip()
    previous = SITE_LEAD_RATE.get(ip, 0)
    if now - previous < 20:
        response = jsonify({"ok": False, "error": "rate_limited"})
        response.status_code = 429
    else:
        SITE_LEAD_RATE[ip] = now
        data = request.get_json(silent=True) or {}
        # Honeypot field: bots that fill it are silently rejected.
        if data.get("website"):
            response = jsonify({"ok": True})
        else:
            name = re.sub(r"[<>]", "", str(data.get("name", "")).strip())[:80]
            phone = re.sub(r"[<>]", "", str(data.get("phone", "")).strip())[:40]
            note = re.sub(r"[<>]", "", str(data.get("note", "")).strip())[:500]
            service = re.sub(r"[<>]", "", str(data.get("service", "")).strip())[:80]
            subservices = data.get("subservices", [])
            if not isinstance(subservices, list):
                subservices = []
            subservices = [re.sub(r"[<>]", "", str(item))[:100] for item in subservices[:12]]
            chat_id = os.environ.get("SITE_LEAD_CHAT_ID")
            token = os.environ.get("TELEGRAM_BOT_TOKEN")
            if not name or not phone:
                response = jsonify({"ok": False, "error": "name_and_phone_required"})
                response.status_code = 400
            elif not chat_id or not token:
                logger.error("Site lead endpoint is not configured: SITE_LEAD_CHAT_ID or TELEGRAM_BOT_TOKEN missing")
                response = jsonify({"ok": False, "error": "not_configured"})
                response.status_code = 503
            else:
                message = (
                    "🆕 ЗАЯВКА С ДЕМО-САЙТА\\n\\n"
                    f"👤 Имя: {name}\\n"
                    f"☎️ Телефон: {phone}\\n"
                    f"🚘 Направление: {service or 'Не выбрано'}\\n"
                    f"🧾 Услуги: {', '.join(subservices) if subservices else 'Не указаны'}\\n"
                    f"💬 Комментарий: {note or 'Нет'}"
                )
                payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
                telegram_request = urllib.request.Request(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    data=payload,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(telegram_request, timeout=10) as result:
                        telegram_result = json.loads(result.read().decode("utf-8"))
                    if not telegram_result.get("ok"):
                        raise RuntimeError("Telegram API rejected the message")
                    response = jsonify({"ok": True})
                except Exception:
                    logger.exception("Could not forward website lead to Telegram")
                    response = jsonify({"ok": False, "error": "delivery_failed"})
                    response.status_code = 502

    response.headers["Access-Control-Allow-Origin"] = allowed_origin
    response.headers["Vary"] = "Origin"
    return response


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Обновить список студий", callback_data="refresh:krd")],
        [InlineKeyboardButton("📍 Стартовый каталог Краснодара", callback_data="krd:0")],
        [InlineKeyboardButton("🔎 Как работает поиск", callback_data="search")],
        [InlineKeyboardButton("ℹ️ О проекте", callback_data="about")],
    ])


def fetch_tavily_businesses():
    """Find only real car-care businesses from focused, city-specific searches."""
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        raise RuntimeError("TAVILY_API_KEY is not configured")

    queries = [
        "детейлинг студия Краснодар полировка кузова керамика адрес телефон -обучение -вакансии",
        "автомойка Краснодар ручная мойка детейлинг адрес телефон -оборудование -вакансии",
        "PDR Краснодар удаление вмятин без покраски мастерская телефон адрес",
        "удаление вмятин без покраски Краснодар мастер PDR контакты",
    ]
    found = {}
    for query_text in queries:
        payload = {
            "api_key": api_key,
            "query": query_text,
            "search_depth": "basic",
            "max_results": 10,
            "include_answer": False,
            "country": "russia",
        }
        request = urllib.request.Request(
            "https://api.tavily.com/search",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            results = json.loads(response.read().decode("utf-8")).get("results", [])

        for result in results:
            url = result.get("url", "")
            title = (result.get("title") or "").strip()
            content = (result.get("content") or "").strip()
            if not url or not title:
                continue
            host = (urllib.parse.urlparse(url).hostname or "").lower()
            if not host:
                continue

            combined = (title + " " + content).lower()
            category = classify_auto_business(title, content)
            if not category or is_generic_listing_title(title):
                continue

            # Use business-specific directory/social cards as discovery sources.
            # A company's own domain is not a prospect without a website.
            if not is_directory_or_social(url):
                continue

            name = extract_business_name(title)
            if not name or len(name) < 3:
                continue
            key = re.sub(r"[^a-zа-я0-9]", "", name.casefold())
            if len(key) < 3:
                continue

            email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", combined)
            telegram_match = re.search(r"(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{5,})", combined)
            phone_number = None
            for phone_candidate in re.findall(r"(?<!\d)\+?\d(?:[\s().-]*\d){8,14}(?!\d)", title + " " + content):
                phone_number = normalize_phone(phone_candidate)
                if phone_number:
                    break

            lead = {
                "name": name[:100],
                "category": category,
                "address": extract_krasnodar_address(title + " " + content),
                "phone": phone_number or "Искать в карточке источника",
                "website": None,
                "note": content[:500] if content else "Найден профиль компании в открытом каталоге.",
                "source": url,
                "email": email_match.group(0) if email_match else None,
                "telegram": ("https://t.me/" + telegram_match.group(1)) if telegram_match else None,
                "site_status": "Проверяется",
                "site_evidence": "Профиль найден в каталоге/соцсети; отдельный сайт ещё проверяется.",
            }
            previous = found.get(key)
            if not previous or (not previous.get("phone") and phone_number):
                found[key] = lead

    return list(found.values())[:20]


def classify_auto_business(title, content):
    text = (title + " " + content).lower()
    if re.search(r"\b(pdr|пдр|удален\w*\s+вмятин\w*|без\s+покраск\w*|беспокрасочн\w*)", text):
        return "PDR"
    if re.search(r"\b(детейлинг|детейлингов\w*|detailing|керамик\w*|полировк\w*\s+(?:кузов\w*|авто))", text):
        return "Детейлинг"
    if re.search(r"\b(автомойк\w*|автомоечн\w*|мойк\w*\s+автомобил\w*|ручн\w*\s+мойк\w*)", text):
        return "Автомойка"
    return None


def is_generic_listing_title(title):
    value = title.lower().strip()
    patterns = (
        r"^(?:автомойки|детейлинг(?:-студии)?|pdr|удаление вмятин).{0,45}(?:краснодар|список|каталог|рейтинг|рядом)",
        r"^(?:топ|лучшие|список|каталог|рейтинг|отзывы|адреса и телефоны)\b",
        r"^(?:услуги|объявления|вакансии|обучение|оборудование)\b",
    )
    return any(re.search(pattern, value) for pattern in patterns)


def extract_business_name(title):
    value = re.split(r"\s+[|—–]\s+|:\s+", title, maxsplit=1)[0].strip()
    value = re.sub(r"\s*[-–—]\s*(?:Краснодар|официальный сайт|телефон|адрес).*$", "", value, flags=re.I).strip()
    if len(value) > 90:
        return ""
    return value


def extract_krasnodar_address(text):
    match = re.search(
        r"(?:г\.?\s*)?Краснодар[, ]{1,5}(?:ул\.?|улица|проспект|пр-т|пер\.?|переулок|ш\.?|шоссе)[^.;\n]{3,90}",
        text,
        flags=re.I,
    )
    return match.group(0).strip()[:180] if match else "Краснодар (адрес уточнить)"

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
    """Search specifically for a standalone company domain; directories are not websites."""
    phone = normalize_phone(lead.get("phone"))
    query = '"' + lead["name"] + '" Краснодар'
    if phone:
        query += " " + phone
    query += " официальный сайт"
    results = tavily_search(query)
    distinctive_tokens = [
        token for token in re.findall(r"[a-zа-я0-9]+", lead["name"].lower())
        if len(token) >= 4 and token not in {
            "детейлинг", "автомойка", "авто", "студия", "центр", "краснодар",
            "сервис", "мойка", "pdr", "детейлинговый",
        }
    ]
    for item in results:
        url = item.get("url", "")
        if not url or is_directory_or_social(url):
            continue
        combined = (item.get("title", "") + " " + item.get("content", "")).lower()
        name_match = any(token in combined for token in distinctive_tokens)
        result_digits = re.sub(r"\D", "", combined)
        phone_digits = re.sub(r"\D", "", phone or "")
        phone_match = len(phone_digits) >= 10 and phone_digits[-10:] in result_digits
        if name_match or phone_match:
            return {
                "status": "Собственный сайт найден",
                "website": url,
                "evidence": "Найден отдельный домен с совпадением по названию или телефону; компания исключается из списка лидов.",
            }
    return {
        "status": "Собственный сайт не найден",
        "website": None,
        "evidence": "Проверены поисковые результаты по названию компании и телефону; отдельный домен не найден. Это не абсолютная гарантия отсутствия сайта.",
    }


def enrich_leads_with_website_check(leads):
    """Only return leads whose standalone website check completed and found no site."""
    checked = []
    for lead in leads[:20]:
        item = dict(lead)
        try:
            result = check_business_website(item)
            if result["status"] != "Собственный сайт не найден":
                continue
            item["site_status"] = result["status"]
            item["website"] = None
            item["site_evidence"] = result["evidence"]
            item["note"] = (item.get("note", "") + " Категория: " + item.get("category", "не определена") + ".").strip()
            checked.append(item)
        except Exception as exc:
            logger.warning("Website check failed for %s: %s", item.get("name"), exc)
            # Do not show an unverified business as a no-website lead.
            continue
    return checked

def lead_text(leads, index, title):
    """Build a Telegram-safe card even when a search provider omits fields."""
    lead = leads[index]

    def display(field, fallback, limit=700):
        value = lead.get(field)
        if value is None:
            return fallback
        value = str(value).strip()
        return value[:limit] if value else fallback

    website = display("website", "Не найден в проверенных результатах", 500)
    site_status = display("site_status", "Проверить вручную", 120)
    site_evidence = display("site_evidence", display("note", "Основание не указано"), 700)
    card = (
        f"📍 {str(title)[:100]} — карточка {index + 1}/{len(leads)}\n\n"
        f"🏢 {display('name', 'Название не указано', 120)}\n"
        f"🚘 Направление: {display('category', 'Автобизнес', 50)}\n"
        f"📌 {display('address', 'Адрес не указан', 250)}\n"
        f"☎️ {display('phone', 'Телефон не указан', 100)}\n"
        f"🌐 Сайт: {website}\n"
        f"🔎 Проверка: {site_status}\n"
        f"🧾 Основание: {site_evidence}\n\n"
        f"📝 {display('note', 'Дополнительная информация отсутствует')}\n\n"
        f"Источник: {display('source', 'Источник не указан', 500)}\n"
        "Статус: кандидат требует ручной проверки. Отсутствие сайта в источнике "
        "не доказывает, что у компании нет сайта."
    )
    if len(card) > 3900:
        card = card[:3800] + "\n\nТекст сокращён. Открой источник для подробностей."
    return card


def pager_keyboard(index, total, prefix, back_callback):
    buttons = []
    if index > 0:
        buttons.append(InlineKeyboardButton("⬅️ Назад", callback_data=f"{prefix}:{index - 1}"))
    if index < total - 1:
        buttons.append(InlineKeyboardButton("Далее ➡️", callback_data=f"{prefix}:{index + 1}"))
    rows = [buttons] if buttons else []
    rows.append([InlineKeyboardButton("📋 К списку / меню", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)


def lead_card_keyboard(index, total, prefix, back_callback, lead):
    keyboard = [list(row) for row in pager_keyboard(index, total, prefix, back_callback).inline_keyboard]
    keyboard.insert(0, [InlineKeyboardButton("📝 Подготовить предложение", callback_data=f"proposal:{prefix}:{index}")])
    return InlineKeyboardMarkup(keyboard)


def normalize_phone(value):
    """Return an international phone number suitable for WhatsApp/tel links."""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 10:
        digits = "7" + digits
    elif len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if 11 <= len(digits) <= 15 and digits[0] != "0":
        return "+" + digits
    return None


def proposal_keyboard(lead):
    rows = []
    email = lead.get("email")
    telegram = lead.get("telegram")
    prefix = lead.get("_prefix", "live")
    index = lead.get("_index", 0)
    if email:
        subject = urllib.parse.quote("Предложение по созданию сайта")
        body = urllib.parse.quote(PROPOSAL_TEXT)
        rows.append([InlineKeyboardButton("✉️ Отправить предложение по email", url=f"mailto:{email}?subject={subject}&body={body}")])
    if telegram:
        # Open Telegram username chat with the proposal prefilled.
        telegram_url = telegram + ("&" if "?" in telegram else "?") + "text=" + urllib.parse.quote(PROPOSAL_TEXT)
        rows.append([InlineKeyboardButton("✈️ Открыть Telegram и написать", url=telegram_url)])
    phone = normalize_phone(lead.get("phone"))
    if phone:
        # Telegram resolves phone numbers only when the person's privacy settings allow it.
        phone_digits = phone.lstrip("+")
        telegram_phone_url = "https://t.me/+" + phone_digits + "?text=" + urllib.parse.quote(PROPOSAL_TEXT)
        rows.append([InlineKeyboardButton("✈️ Открыть Telegram по номеру и написать", url=telegram_phone_url)])
    source = lead.get("source")
    if source and str(source).startswith(("https://", "http://")):
        rows.append([InlineKeyboardButton("🔎 Открыть источник и контакты", url=source)])
    rows.append([InlineKeyboardButton("📋 Скопировать текст предложения", callback_data=f"proposalcopy:{prefix}:{index}")])
    rows.append([InlineKeyboardButton("⬅️ Назад к карточке", callback_data=f"proposalback:{prefix}:{index}")])
    return InlineKeyboardMarkup(rows)


def starter_list_text():
    lines = ["📍 СТАРТОВЫЙ КАТАЛОГ — КРАСНОДАР", ""]
    for i, lead in enumerate(KRASNODAR_LEADS, start=1):
        status = "сайт указан" if lead.get("website") else "сайт не подтверждён"
        lines.append(f"{i}. {lead.get('name') or 'Название не указано'} — {status}")
    return "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "Привет! Это DETAILING CLIENT FINDER.\n\n"
        "Ищем детейлинг-студии, которым может подойти создание или улучшение сайта. "
        "Начинаем с Краснодара.\n\n"
        "Кнопка обновления ищет компании в открытых веб-источниках. "
        "Покрытие карты неполное, поэтому результаты нужно проверять."
    )
    await update.effective_message.reply_text(text, reply_markup=main_menu())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("/start — главное меню\n/help — помощь")


async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(f"Твой Telegram ID: `{update.effective_chat.id}`", parse_mode="Markdown")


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

        await query.edit_message_text("🔄 Ищу детейлинг-студии, автомойки и PDR в поиске Tavily. Обычно это занимает несколько секунд…")
        try:
            results = await asyncio.to_thread(fetch_tavily_businesses)
            results = await asyncio.to_thread(enrich_leads_with_website_check, results)
            LIVE_LEADS = results
            LAST_REFRESH = time.time()
        except Exception:
            logger.exception("Refresh failed during Tavily lookup")
            await query.edit_message_text(
                "Не удалось обновить список. Проверь Logs в Render: там указано, какой внешний источник недоступен. "
                "Попробуй позже или открой стартовый каталог.",
                reply_markup=main_menu(),
            )
            return

        if not LIVE_LEADS:
            await query.edit_message_text(
                "В поисковой выдаче не нашлось подходящих записей. "
                "Это не означает, что в Краснодаре нет студий: не все компании отмечены на карте.",
                reply_markup=main_menu(),
            )
            return

        await query.edit_message_text(
            f"✅ Поиск завершён. Найдено кандидатов: {len(LIVE_LEADS)}.\n\n"
            "Это кандидаты из поисковой выдачи, а не полный список рынка. "
            "Открой карточки и проверь данные перед использованием.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 Показать результаты", callback_data="live:list")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="home")],
            ]),
        )
        return

    if data.startswith("proposalcopy:"):
        parts = data.split(":")
        if len(parts) == 3:
            prefix, raw_index = parts[1], parts[2]
            source_leads = LIVE_LEADS if prefix == "live" else KRASNODAR_LEADS if prefix == "krd" else []
            try:
                index = int(raw_index)
            except ValueError:
                index = -1
            if 0 <= index < len(source_leads):
                await query.message.reply_text(
                    "📋 ТЕКСТ ДЛЯ КОПИРОВАНИЯ\n\n" + PROPOSAL_TEXT
                )
                await query.answer("Текст отправлен отдельным сообщением")
                return
        await query.answer("Не удалось найти предложение", show_alert=True)
        return

    if data.startswith("proposalback:"):
        parts = data.split(":")
        if len(parts) == 3:
            prefix, raw_index = parts[1], parts[2]
            source_leads = LIVE_LEADS if prefix == "live" else KRASNODAR_LEADS if prefix == "krd" else []
            try:
                index = int(raw_index)
            except ValueError:
                index = -1
            if 0 <= index < len(source_leads):
                await query.edit_message_text(
                    lead_text(source_leads, index, "ПОИСК — КРАСНОДАР" if prefix == "live" else "СТАРТОВЫЙ КАТАЛОГ"),
                    reply_markup=lead_card_keyboard(index, len(source_leads), prefix, "live:list" if prefix == "live" else "krd:list", source_leads[index]),
                )
                return
        await query.edit_message_text("Карточка не найдена.", reply_markup=main_menu())
        return

    if data.startswith("proposal:"):
        parts = data.split(":")
        if len(parts) == 3:
            prefix, raw_index = parts[1], parts[2]
            source_leads = LIVE_LEADS if prefix == "live" else KRASNODAR_LEADS if prefix == "krd" else []
            try:
                index = int(raw_index)
            except ValueError:
                index = -1
            if 0 <= index < len(source_leads):
                lead = dict(source_leads[index])
                lead["_prefix"] = prefix
                lead["_index"] = index
                contact_lines = []
                if lead.get("email"):
                    contact_lines.append("Email: " + lead["email"])
                if lead.get("telegram"):
                    contact_lines.append("Telegram: " + lead["telegram"])
                if not contact_lines:
                    contact_lines.append("Контакты для отправки пока не найдены. Проверь источник и добавь опубликованный рабочий контакт вручную.")
                await query.edit_message_text(
                    "📝 ЧЕРНОВИК ДЛЯ " + lead["name"] + "\n\n" +
                    PROPOSAL_TEXT + "\n\n" +
                    "Контакты:\n" + "\n".join(contact_lines) +
                    "\n\nНажми кнопку открытия Telegram: чат откроется с подготовленным текстом. Проверь адресата и нажми «Отправить» в Telegram. Бот не может первым отправлять личные сообщения незнакомым пользователям.",
                    reply_markup=proposal_keyboard(lead),
                    disable_web_page_preview=False,
                )
                return
        await query.edit_message_text("Не удалось открыть черновик. Вернись к списку и выбери компанию снова.", reply_markup=main_menu())
        return

    if data == "live:list":
        if not LIVE_LEADS:
            await query.edit_message_text("Сначала нажми «Обновить список студий».", reply_markup=main_menu())
            return
        lines = ["🔄 РЕЗУЛЬТАТЫ ПОСЛЕДНЕГО ПОИСКА — КРАСНОДАР", ""]
        for i, lead in enumerate(LIVE_LEADS, start=1):
            name = str(lead.get("name") or "Название не указано").strip()
            lines.append(f"{i}. {name[:120]}")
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
        except (ValueError, IndexError):
            index = -1

        if not (0 <= index < len(LIVE_LEADS)):
            await query.edit_message_text(
                "Карточка не найдена. Возможно, бот перезапустился и список поиска сбросился. "
                "Нажми «Обновить список студий» и открой карточку снова.",
                reply_markup=main_menu(),
            )
            return

        card = lead_text(LIVE_LEADS, index, "ПОИСК — КРАСНОДАР")
        keyboard = lead_card_keyboard(
            index, len(LIVE_LEADS), "live", "live:list", LIVE_LEADS[index]
        )
        try:
            # Keep navigation in one Telegram message; if editing is not allowed,
            # fall back to sending a separate card instead of silently failing.
            await query.edit_message_text(
                card,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
        except Exception:
            logger.exception("Could not edit results message; trying to send card separately")
            try:
                await context.bot.send_message(
                    chat_id=query.message.chat_id,
                    text=card,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
            except Exception:
                logger.exception("Failed to send live lead card")
                await query.message.reply_text(
                    "Не удалось показать карточку. Попробуй обновить список ещё раз.",
                    reply_markup=main_menu(),
                )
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
                reply_markup=lead_card_keyboard(index, len(KRASNODAR_LEADS), "krd", "krd:list", KRASNODAR_LEADS[index]),
            )
        else:
            await query.edit_message_text("Карточка не найдена. Нажми /start.", reply_markup=main_menu())
        return

    if data == "home":
        await query.edit_message_text("Главное меню DETAILING CLIENT FINDER", reply_markup=main_menu())
    elif data == "search":
        await query.edit_message_text(
            "🔎 Поиск выполняется по кнопке через Tavily по открытым веб-результатам. "
            "Поисковая выдача может быть неполной и содержать каталоги вместо самих компаний. "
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


async def safe_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Log callback failures and show a useful, sanitized diagnostic to the user."""
    try:
        await button_handler(update, context)
    except Exception as exc:
        query = update.callback_query
        callback = (query.data or "unknown") if query else "unknown"
        logger.exception("Unhandled callback error: callback=%s", callback)

        # Telegram can return this when a user taps an already-open card again.
        if "Message is not modified" in str(exc):
            if query:
                try:
                    await query.answer("Карточка уже открыта.")
                except Exception:
                    logger.exception("Could not acknowledge unchanged message")
            return

        if query and query.message:
            detail = f"{type(exc).__name__}: {str(exc)[:240]}"
            try:
                await query.message.reply_text(
                    "Не удалось выполнить действие.\n"
                    f"Диагностика: {detail}\n\n"
                    "Попробуй ещё раз. Если ошибка повторится, пришли скриншот этого сообщения.",
                    reply_markup=main_menu(),
                )
            except Exception:
                logger.exception("Could not notify user about callback error")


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
    application.add_handler(CommandHandler("myid", myid_command))
    application.add_handler(CallbackQueryHandler(safe_button_handler))
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
