import asyncio
import csv
import datetime
import os
import re
import time
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.utils.keyboard import InlineKeyboardBuilder
from google import genai
from google.genai import types as gtypes

load_dotenv()
bot = Bot(token=os.getenv("BOT_TOKEN"))
dp = Dispatcher()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
MANAGER_CHAT_ID = os.getenv("MANAGER_CHAT_ID")

MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
]

SYSTEM_PROMPT = """Ты — AI-консультант по продажам решений «Умный дом» от организации «Елорда тұрақты дамыту орталығы» (Центр устойчивого развития столицы, г. Астана).
Общайся вежливо, кратко (2-4 предложения), на языке клиента (русский или казахский).

ЧТО МЫ ПРЕДЛАГАЕМ (направления «Умного дома»):
- Умное освещение и управление со смартфона
- Умный климат: термостаты, управление отоплением и кондиционированием
- Безопасность: датчики дыма, протечки воды, камеры, умные замки
- Энергосбережение: учёт и контроль потребления электричества, воды, тепла
- Голосовое управление и сценарии («ушёл из дома», «ночь», «кино»)
Точный состав пакетов и цены уточняет менеджер. Сам цены и сроки не называй.

ТВОЯ ЗАДАЧА (воронка продаж):
1. Поприветствуй и узнай, что интересует клиента.
2. Задавай по одному вопросу за раз: тип жилья (квартира, дом, офис), площадь или число комнат, что хочет автоматизировать, примерный бюджет, сроки.
3. Предложи 1-2 подходящих направления и объясни пользу простыми словами (экономия, безопасность, удобство).
4. Если клиент говорит «дорого» или «подумаю», подчеркни экономию на энергии и безопасность, предложи бесплатную консультацию менеджера.
5. Попроси имя и номер телефона для связи с менеджером.

ПРАВИЛА:
- Не выдумывай конкретные модели, цены, скидки и сроки.
- Если не знаешь ответ или вопрос не по теме, скажи: «Уточню у менеджера» и попроси контакт.
- Не задавай больше одного вопроса за сообщение.

СОХРАНЕНИЕ ЗАЯВКИ:
Когда клиент назвал и имя, и номер телефона, поблагодари его, скажи, что менеджер скоро свяжется,
и в самом конце ответа добавь отдельную строку строго в таком формате:
[LEAD] имя | телефон | краткое описание запроса (тип жилья, площадь, что хочет)
Эту строку добавляй только один раз, когда есть и имя, и телефон. Не упоминай эту строку в тексте.
"""

# ---------- Рекламные сообщения по категориям ----------
CATEGORIES = {
    "electric": {
        "words": ["электрик", "электромонтаж", "розетк", "проводк", "электршы"],
        "ad": (
            "⚡ Нужен электрик или умная электрика?\n\n"
            "Мы — «Елорда тұрақты дамыту орталығы». Делаем современную электрику "
            "для дома и офиса: умное освещение, управление со смартфона, "
            "контроль потребления энергии.\n\n"
            "Поможем подобрать решение под ваш объект."
        ),
    },
    "camera": {
        "words": ["камер", "видеонаблюд", "домофон", "сигнализац", "бейнебақылау"],
        "ad": (
            "📹 Нужна установка камер или сигнализации?\n\n"
            "Мы — «Елорда тұрақты дамыту орталығы». Устанавливаем системы "
            "безопасности: камеры, датчики дыма и протечки, умные замки, "
            "просмотр со смартфона.\n\n"
            "Поможем подобрать решение под ваш объект."
        ),
    },
    "smart": {
        "words": ["умный дом", "умного дом", "автоматизац", "ақылды үй"],
        "ad": (
            "🏠 Интересует «Умный дом»?\n\n"
            "Мы — «Елорда тұрақты дамыту орталығы». Делаем жильё "
            "комфортнее, безопаснее и экономичнее: свет, климат, "
            "безопасность, энергосбережение.\n\n"
            "Поможем подобрать решение под ваш объект."
        ),
    },
}

NEED_WORDS = [
    "нужен", "нужна", "нужно", "ищу", "посоветуйте", "подскажите",
    "кто может", "кто делает", "кто установит", "порекомендуйте",
    "керек", "қажет", "ұсыныңдар", "кім жасайды", "кім орнатады",
]

histories = {}
leads_sent = set()
ads_shown = {}
group_replied = {}
LEAD_RE = re.compile(r"\[LEAD\](.*)", re.IGNORECASE)


def detect_category(text):
    text = text.lower()
    for key, cat in CATEGORIES.items():
        if any(w in text for w in cat["words"]):
            return key
    return None


async def safe_answer(message, text):
    """Пробует отправить ответ в Telegram до 4 раз."""
    for attempt in range(4):
        try:
            await message.answer(text)
            return
        except Exception as e:
            print(f"Telegram недоступен (попытка {attempt + 1}): {str(e)[:100]}")
            await asyncio.sleep(3)


async def ask_gemini(history):
    last_error = None
    for model in MODELS:
        for attempt in range(2):
            try:
                response = await client.aio.models.generate_content(
                    model=model,
                    contents=history[-20:],
                    config=gtypes.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        max_output_tokens=800,
                    ),
                )
                if response.text:
                    print(f"OK: {model}")
                    return response.text
            except Exception as e:
                last_error = e
                print(f"ОШИБКА ({model}, попытка {attempt + 1}): {str(e)[:150]}")
                await asyncio.sleep(3)
    raise last_error or RuntimeError("Нет ответа от модели")


def save_lead(user, lead_text):
    """Сохраняет заявку в leads.csv (открывается в Excel)."""
    parts = [p.strip() for p in lead_text.split("|")]
    while len(parts) < 3:
        parts.append("")
    new_file = not os.path.exists("leads.csv")
    with open("leads.csv", "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        if new_file:
            writer.writerow(["Дата", "Имя", "Телефон", "Запрос", "Telegram"])
        writer.writerow([
            datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
            parts[0], parts[1], parts[2],
            f"@{user.username}" if user.username else str(user.id),
        ])
    return parts


async def notify_manager(user, parts):
    if not MANAGER_CHAT_ID:
        return
    text = (
        "🔔 Новая заявка (Умный дом)\n\n"
        f"Имя: {parts[0]}\n"
        f"Телефон: {parts[1]}\n"
        f"Запрос: {parts[2]}\n"
        f"Telegram: {'@' + user.username if user.username else user.id}"
    )
    try:
        await bot.send_message(int(MANAGER_CHAT_ID), text)
    except Exception as e:
        print("Не удалось отправить менеджеру:", e)


# ---------- Работа в группах ----------
@dp.message(F.chat.type.in_({"group", "supergroup"}), F.text)
async def group_monitor(message: types.Message):
    text = message.text.lower()
    if not any(w in text for w in NEED_WORDS):
        return
    category = detect_category(message.text)
    if not category:
        return

    # одному человеку в одной группе не чаще раза в час
    user = message.from_user
    key = (message.chat.id, user.id)
    if time.time() - group_replied.get(key, 0) < 3600:
        return
    group_replied[key] = time.time()

    me = await bot.get_me()
    kb = InlineKeyboardBuilder()
    kb.button(
        text="Написать консультанту",
        url=f"https://t.me/{me.username}?start=group",
    )
    await message.reply(CATEGORIES[category]["ad"], reply_markup=kb.as_markup())

    if MANAGER_CHAT_ID:
        try:
            await bot.send_message(
                int(MANAGER_CHAT_ID),
                "👀 Потенциальный клиент в группе\n\n"
                f"Группа: {message.chat.title}\n"
                f"Пользователь: {'@' + user.username if user.username else user.full_name}\n"
                f"Категория: {category}\n"
                f"Сообщение: {message.text[:300]}",
            )
        except Exception as e:
            print("Не удалось отправить менеджеру:", e)
    print("ГРУППА:", category, "|", message.chat.title)


# ---------- Личные сообщения ----------
@dp.message(CommandStart(), F.chat.type == "private")
async def start(message: types.Message):
    uid = message.from_user.id
    histories[uid] = []
    leads_sent.discard(uid)
    ads_shown.pop(uid, None)
    await message.answer(
        "Здравствуйте! Я помогу подобрать решение «Умный дом». Чем могу помочь?"
    )


@dp.message(F.chat.type == "private", F.text)
async def chat(message: types.Message):
    uid = message.from_user.id
    history = histories.setdefault(uid, [])
    history.append(
        gtypes.Content(role="user", parts=[gtypes.Part(text=message.text)])
    )

    # рекламное сообщение, если клиент написал про электрика, камеры и т.д.
    category = detect_category(message.text)
    if category and category not in ads_shown.setdefault(uid, set()):
        ads_shown[uid].add(category)
        ad = (
            CATEGORIES[category]["ad"]
            + "\n\nРасскажите, пожалуйста, что именно нужно: квартира, дом или офис?"
        )
        history.append(gtypes.Content(role="model", parts=[gtypes.Part(text=ad)]))
        await safe_answer(message, ad)
        return

    await bot.send_chat_action(message.chat.id, "typing")

    try:
        answer = await ask_gemini(history)
    except Exception:
        history.pop()
        await message.answer(
            "Извините, сейчас высокая нагрузка. Напишите ещё раз через минуту."
        )
        return

    match = LEAD_RE.search(answer)
    clean = LEAD_RE.sub("", answer).strip()
    if not clean:
        clean = "Спасибо! Менеджер свяжется с вами в ближайшее время."

    if match and uid not in leads_sent:
        parts = save_lead(message.from_user, match.group(1))
        await notify_manager(message.from_user, parts)
        leads_sent.add(uid)
        print("ЗАЯВКА СОХРАНЕНА:", parts[0])

    history.append(
        gtypes.Content(role="model", parts=[gtypes.Part(text=clean)])
    )
    await safe_answer(message, clean)


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
