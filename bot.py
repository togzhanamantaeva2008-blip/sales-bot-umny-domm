import asyncio
import csv
import datetime
import os
import re
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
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

histories = {}
leads_sent = set()
LEAD_RE = re.compile(r"\[LEAD\](.*)", re.IGNORECASE)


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
                await asyncio.sleep(2)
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


@dp.message(CommandStart())
async def start(message: types.Message):
    histories[message.from_user.id] = []
    leads_sent.discard(message.from_user.id)
    await message.answer(
        "Здравствуйте! Я помогу подобрать решение «Умный дом». Чем могу помочь?"
    )


@dp.message()
async def chat(message: types.Message):
    uid = message.from_user.id
    history = histories.setdefault(uid, [])
    history.append(
        gtypes.Content(role="user", parts=[gtypes.Part(text=message.text)])
    )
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