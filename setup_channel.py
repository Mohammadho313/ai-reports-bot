import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
AVATAR_PATH = BASE_DIR / "channel_avatar.jpg"

CHANNEL_BIO = (
    "گزیده مهم‌ترین گزارش‌های پژوهشی، فنی و ایمنی هوش مصنوعی "
    "(OpenAI، Anthropic، DeepMind و arXiv) به فارسی روان — "
    "پایش، انتخاب و سردبیری خودکار با Gemini 🤖📡"
)

WELCOME_MESSAGE = """<b>🤖 به کانال گزارش‌های برگزیده هوش مصنوعی خوش آمدید!</b>

اینجا خبری از اخبار زرد و تیترهای کلیک‌بیتی نیست.
در این کانال، به‌صورت کاملاً هوشمند و روزانه، مهم‌ترین گزارش‌های پژوهشی، امنیتی و فنی آزمایشگاه‌های پیشرو دنیا رصد، گزینش و به فارسی روان خلاصه می‌شوند:

▪️ <b>آزمایشگاه‌های مرجع:</b> OpenAI، Anthropic، Google DeepMind
▪️ <b>پژوهش‌ها و مقالات منتخب:</b> arXiv، Hugging Face، MIT Tech Review و تحلیل‌های مهندسی AI
▪️ <b>محورها:</b> ایمنی و هم‌ترازی (AI Safety)، مدل‌های پیشرو، سیستم‌های عاملی (Agents) و گزارش‌های دست‌اول

⚡ تمام فرآیند رصد منابع، امتیازدهی، انتخاب گزارش‌های برتر، تولید کاور و نگارش فارسی در این کانال به‌طور خودکار توسط <b>Gemini</b> انجام می‌شود.

📌 نوتیفیکیشن کانال را روشن نگه دارید و اگر مطلبی برایتان مفید بود، برای دوستان علاقه‌مندتان فوروارد کنید.

📡 @ai_reports2026"""


def api_post(method: str, **kwargs) -> dict:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    resp = requests.post(url, timeout=30, **kwargs)
    try:
        data = resp.json()
    except Exception:
        data = {"ok": False, "description": resp.text}
    if not resp.ok or not data.get("ok"):
        print(f"[WARN] {method} failed: {data.get('description', resp.text)}")
    else:
        print(f"[OK] {method} succeeded.")
    return data


def main() -> int:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHANNEL_ID:
        print("[ERROR] TELEGRAM_BOT_TOKEN or TELEGRAM_CHANNEL_ID missing.")
        return 1

    # 1. Set Channel Bio / Description
    api_post(
        "setChatDescription",
        json={"chat_id": TELEGRAM_CHANNEL_ID, "description": CHANNEL_BIO},
    )

    # 2. Set Channel Profile Photo
    if AVATAR_PATH.exists():
        with AVATAR_PATH.open("rb") as f:
            api_post(
                "setChatPhoto",
                data={"chat_id": TELEGRAM_CHANNEL_ID},
                files={"photo": ("channel_avatar.jpg", f, "image/jpeg")},
            )
    else:
        print(f"[WARN] Avatar file not found at {AVATAR_PATH}")

    # 3. Send & Pin Welcome Message
    res = api_post(
        "sendMessage",
        json={
            "chat_id": TELEGRAM_CHANNEL_ID,
            "text": WELCOME_MESSAGE,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
    )
    msg_id = res.get("result", {}).get("message_id")
    if msg_id:
        api_post(
            "pinChatMessage",
            json={
                "chat_id": TELEGRAM_CHANNEL_ID,
                "message_id": msg_id,
                "disable_notification": True,
            },
        )

    print("[DONE] Channel branding setup finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
