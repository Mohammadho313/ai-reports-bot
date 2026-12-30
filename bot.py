import html
import io
import json
import os
import re
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import feedparser
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
SOURCES_FILE = BASE_DIR / "sources.json"
STATE_FILE = BASE_DIR / "state.json"

load_dotenv(BASE_DIR / ".env")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")
MAX_POSTS_OVERRIDE = os.getenv("MAX_POSTS_OVERRIDE", "").strip()
INCLUDE_POLL_ENV = os.getenv("INCLUDE_POLL", "").strip().lower()


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def call_gemini_with_retry(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig | None = None,
    max_attempts: int = 5,
) -> str:
    """Calls Gemini with exponential backoff on temporary 503/429 spikes."""
    delay = 10
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=config,
            )
            return (resp.text or "").strip()
        except Exception as exc:
            last_err = exc
            msg = str(exc)
            if any(code in msg for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                print(f"[WARN] Gemini busy (attempt {attempt}/{max_attempts}): waiting {delay}s...")
                time.sleep(delay)
                delay = min(delay * 2, 60)
            else:
                raise
    raise RuntimeError(f"Gemini failed after {max_attempts} attempts: {last_err}")


def clean_html_text(raw: str, max_chars: int = 3500) -> str:
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
    return text[:max_chars]


def fetch_article_and_image(url: str, fallback_summary: str) -> tuple[str, str | None]:
    """Fetches article text and tries to extract its og:image / twitter:image."""
    og_image: str | None = None
    try:
        resp = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0 (compatible; AIReportsBot/2.0)"},
        )
        if resp.ok and "text/html" in resp.headers.get("Content-Type", ""):
            soup = BeautifulSoup(resp.text, "html.parser")
            for prop in ("og:image", "twitter:image"):
                meta = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
                if meta and meta.get("content"):
                    candidate = urljoin(url, meta["content"].strip())
                    if candidate.startswith("http"):
                        og_image = candidate
                        break
            extracted = clean_html_text(resp.text, max_chars=6000)
            if len(extracted) > 250:
                return extracted, og_image
    except Exception as exc:
        print(f"[WARN] Could not fetch full page for {url}: {exc}")
    return clean_html_text(fallback_summary, max_chars=3000), og_image


def download_image_bytes(image_url: str) -> bytes | None:
    try:
        resp = requests.get(
            image_url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0 (compatible; AIReportsBot/2.0)"},
        )
        ct = resp.headers.get("Content-Type", "").lower()
        if resp.ok and ("image/" in ct) and 5_000 < len(resp.content) < 8_000_000:
            # Verify valid image via Pillow and convert to PNG/JPEG cleanly
            img = Image.open(io.BytesIO(resp.content))
            if img.width >= 300 and img.height >= 200:
                out = io.BytesIO()
                img.convert("RGB").save(out, format="JPEG", quality=90)
                return out.getvalue()
    except Exception as exc:
        print(f"[WARN] Could not download og:image {image_url}: {exc}")
    return None


def generate_editorial_cover_card(source: str, category: str, title_en: str, score: int) -> bytes:
    """Generates a sleek dark-mode editorial cover image when no og:image is available."""
    w, h = 1200, 675
    img = Image.new("RGB", (w, h), (11, 19, 43))
    draw = ImageDraw.Draw(img)

    # Subtle vertical gradient
    for y in range(h):
        r = int(11 + (y / h) * 14)
        g = int(19 + (y / h) * 24)
        b = int(43 + (y / h) * 38)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Decorative geometric accent bars & circles
    draw.rectangle([(0, 0), (w, 10)], fill=(56, 189, 248))
    draw.ellipse([(880, -120), (1320, 320)], outline=(30, 64, 110), width=3)
    draw.ellipse([(930, -70), (1270, 270)], outline=(56, 189, 248), width=2)
    draw.rounded_rectangle([(60, 58), (1140, 617)], radius=24, outline=(38, 62, 98), width=2)

    # Load clean sans-serif font (Linux GitHub runner DejaVuSans or fallback)
    def load_font(size: int, bold: bool = False):
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        ]
        for path in candidates:
            if os.path.exists(path):
                return ImageFont.truetype(path, size=size)
        return ImageFont.load_default()

    font_badge = load_font(22, bold=True)
    font_title = load_font(44, bold=True)
    font_meta = load_font(24, bold=False)
    font_brand = load_font(24, bold=True)

    # Top pill badges: Source + Score
    badge_text = f"  {source.upper()}  •  {category.upper()}  "
    draw.rounded_rectangle([(96, 98), (96 + min(760, len(badge_text) * 13), 146)], radius=12, fill=(20, 52, 92))
    draw.text((112, 109), badge_text[:58], font=font_badge, fill=(125, 211, 252))

    score_text = f"AI SCORE  {score}/10"
    draw.rounded_rectangle([(910, 98), (1104, 146)], radius=12, fill=(14, 107, 122))
    draw.text((930, 109), score_text, font=font_badge, fill=(255, 255, 255))

    # Main Title (wrapped cleanly)
    wrapped = textwrap.wrap(title_en, width=38)[:4]
    y_cursor = 205
    for line in wrapped:
        draw.text((100, y_cursor), line, font=font_title, fill=(248, 250, 252))
        y_cursor += 64

    # Accent divider
    draw.rectangle([(100, 510), (320, 516)], fill=(56, 189, 248))

    # Footer branding
    channel_label = TELEGRAM_CHANNEL_ID or "@ai_reports2026"
    draw.text((100, 542), "AI INTELLIGENCE BRIEFING", font=font_meta, fill=(148, 163, 184))
    draw.text((860, 542), channel_label, font=font_brand, fill=(56, 189, 248))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def collect_new_items(feeds: list[dict], seen_urls: set[str], per_feed_limit: int = 5) -> list[dict]:
    items: list[dict] = []
    for feed_cfg in feeds:
        feed_url = feed_cfg["url"]
        source_name = feed_cfg["name"]
        category = feed_cfg.get("category", "AI")
        try:
            parsed = feedparser.parse(feed_url)
            for entry in parsed.entries[:per_feed_limit]:
                link = (entry.get("link") or "").strip()
                title = (entry.get("title") or "").strip()
                if not link or not title or link in seen_urls:
                    continue
                summary = entry.get("summary") or entry.get("description") or ""
                items.append(
                    {
                        "source": source_name,
                        "category": category,
                        "title": title,
                        "url": link,
                        "summary": clean_html_text(summary, max_chars=900),
                    }
                )
        except Exception as exc:
            print(f"[WARN] Failed to parse feed {source_name} ({feed_url}): {exc}")
    return items


def select_top_reports(
    client: genai.Client,
    candidates: list[dict],
    max_posts: int,
    min_score: int,
) -> list[dict]:
    if not candidates:
        return []

    numbered = []
    for idx, item in enumerate(candidates):
        numbered.append(
            f"[{idx}] Source: {item['source']} | Category: {item['category']}\n"
            f"Title: {item['title']}\n"
            f"Summary: {item['summary'][:380]}\n"
        )
    catalog_text = "\n".join(numbered)

    prompt = f"""
You are the Chief Editor of a fast-growing Persian Telegram channel (@ai_reports2026) covering the MOST FASCINATING stories in AI, science, and robotics.

Prioritize stories that fit any of these 5 high-interest pillars:
1. 🚨 خروج از کنترل و ایمنی AI: Misalignment, goal drift, scheming, cyber/AI incidents, autonomous agents bypassing guardrails, surprising emergent behaviors.
2. 🧬 کشف علمی با AI: Breakthroughs in biology, medicine, drugs, neuroscience, math, physics, materials, or climate powered by AI.
3. 🏗️ ابرپروژه‌های AI و رباتیک: Massive AI datacenters, supercomputers, next-gen chips, humanoid robots, brain-computer interfaces, national/global mega-projects.
4. 🧠 مدل‌ها و ابزارهای نسل جدید: Major frontier or open-source model releases, reasoning/coding leaps, groundbreaking AI capabilities.
5. 🌍 آینده و جامعه با AI: Surprising experiments on human-AI interaction, major economic/work shifts, or high-impact AI investigations.

Review the candidates below and pick the TOP {max_posts} most compelling, shareable, and diverse report(s).
Score each from 1 to 10. Always try to select {max_posts} strong item(s) with score >= {min_score} if reasonable candidates exist (skip only pure spam, ads, or completely non-tech fluff).

Return ONLY valid JSON:
{{
  "selected": [
    {{
      "index": 0,
      "score": 8,
      "pillar": "خروج از کنترل و ایمنی AI | کشف علمی با AI | ابرپروژه‌های AI و رباتیک | مدل‌های نسل جدید | آینده با AI",
      "reason": "Short reason"
    }}
  ]
}}

Candidates:
{catalog_text}
"""
    raw = call_gemini_with_retry(
        client,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )

    try:
        data = json.loads(raw)
    except Exception as exc:
        print(f"[ERROR] Failed to parse selection JSON: {exc}\nRaw: {raw}")
        return []

    chosen: list[dict] = []
    for entry in data.get("selected", []):
        idx = entry.get("index")
        score = entry.get("score", 0)
        if isinstance(idx, int) and 0 <= idx < len(candidates) and score >= min_score:
            item = dict(candidates[idx])
            item["score"] = score
            item["pillar"] = entry.get("pillar", "گزارش ویژه AI")
            item["reason"] = entry.get("reason", "")
            chosen.append(item)

    chosen.sort(key=lambda x: x["score"], reverse=True)
    return chosen[:max_posts]


def generate_persian_telegram_post(client: genai.Client, item: dict, full_text: str) -> str:
    channel_tag = TELEGRAM_CHANNEL_ID or "@ai_reports2026"
    pillar = item.get("pillar", "گزارش ویژه AI")
    prompt = f"""
شما سردبیر خلاق و خوش‌قلم یک کانال تلگرام تخصصی و پرمخاطب فارسی ({channel_tag}) با تمرکز بر ۵ محور جذاب هستید:
1) 🚨 خروج هوش مصنوعی از کنترل و حوادث ایمنی
2) 🧬 کشفیات علمی و پزشکی شگفت‌انگیز با AI
3) 🏗️ ابرپروژه‌ها، تراشه‌ها و رباتیک
4) 🧠 مدل‌ها و ابزارهای نسل جدید AI
5) 🌍 آینده، جامعه و آزمایش‌های شگفت‌انگیز AI

بر اساس اطلاعات زیر، یک پست تلگرامی **بسیار گیرا، کنجکاوی‌برانگیز، دقیق و فورواردشدنی** به فارسی روان (با رعایت نیم‌فاصله) بنویسید.

قوانین بسیار مهم:
- فقط از تگ‌های HTML مجاز تلگرام استفاده کنید: <b> و <i> و <a href="..."> و <code>.
- از مارک‌داون مثل ** یا ## استفاده نکنید.
- طول کل متن خروجی حداکثر ۷۵۰ کاراکتر باشد (تا به‌زیبایی زیر عکس کاور جا شود).
- ساختار پست:
  1. خط اول: تگ محور داخل <code>...</code> (مثلاً <code>🚨 خروج از کنترل و ایمنی AI</code> یا <code>🧬 کشف علمی با AI</code> یا <code>🏗️ ابرپروژه‌های AI و رباتیک</code> یا <code>🧠 مدل‌های نسل جدید</code> یا <code>🌍 آینده با AI</code>)
  2. تیتر قلاب‌دار و جذاب (دقیق و بدون دروغ) داخل <b>...</b>
  3. ۲ خط روایت جذاب از اصل ماجرا
  4. <b>نکات کلیدی:</b> ۳ بولت کوتاه و خواندنی با ▪️
  5. یک جمله کوتاه و تکان‌دهنده تحت عنوان <b>چرا مهم است؟</b>
  6. ۲ تا ۳ هشتگ مرتبط فارسی/انگلیسی
- لینک منبع و آیدی کانال را خودمان اضافه می‌کنیم.
- هیچ ادعایی که در متن زیر نیست اضافه نکنید.

محور پیشنهادی: {pillar}
منبع: {item['source']}
عنوان اصلی: {item['title']}
متن/چکیده گزارش:
{full_text}
"""
    body = call_gemini_with_retry(
        client,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.45),
    )
    safe_url = html.escape(item["url"], quote=True)
    safe_source = html.escape(item["source"])
    footer = f'\n\n🔗 <a href="{safe_url}">مطالعه گزارش اصلی ({safe_source})</a>\n📡 {channel_tag}'
    return body + footer


def generate_interactive_poll(client: genai.Client, featured_item: dict) -> dict | None:
    prompt = f"""
بر اساس گزارش هوش مصنوعی زیر، یک نظرسنجی کوتاه، جذاب و چالشی به زبان فارسی برای اعضای کانال تلگرام تخصصی هوش مصنوعی طراحی کن.

قوانین:
- سوال (question) حداکثر ۱۸۰ کاراکتر باشد و با ایموجی مناسب شروع شود.
- بین ۳ تا ۴ گزینه کوتاه و متمایز (هر گزینه حداکثر ۷۰ کاراکتر) بساز.
- خروجی فقط JSON معتبر با این ساختار باشد:
{{
  "question": "سوال نظرسنجی؟",
  "options": ["گزینه ۱", "گزینه ۲", "گزینه ۳", "گزینه ۴"]
}}

عنوان گزارش: {featured_item['title']}
خلاصه: {featured_item['summary'][:500]}
"""
    try:
        raw = call_gemini_with_retry(
            client,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.5,
            ),
        )
        data = json.loads(raw)
        q = str(data.get("question", "")).strip()[:255]
        opts = [str(o).strip()[:95] for o in data.get("options", []) if str(o).strip()][:4]
        if q and len(opts) >= 2:
            return {"question": q, "options": opts}
    except Exception as exc:
        print(f"[WARN] Could not generate poll: {exc}")
    return None


def send_telegram_photo_or_message(text: str, image_bytes: bytes | None) -> dict:
    # Telegram photo caption limit is 1024 characters
    if image_bytes and len(text) <= 1020:
        api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
        resp = requests.post(
            api_url,
            data={
                "chat_id": TELEGRAM_CHANNEL_ID,
                "caption": text,
                "parse_mode": "HTML",
            },
            files={"photo": ("cover.jpg", image_bytes, "image/jpeg")},
            timeout=30,
        )
        if resp.ok:
            return resp.json()
        print(f"[WARN] sendPhoto failed ({resp.status_code}): {resp.text}. Falling back to sendMessage...")

    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    resp = requests.post(api_url, json=payload, timeout=20)
    if not resp.ok:
        print(f"[WARN] HTML send failed ({resp.status_code}): {resp.text}. Retrying plain text...")
        plain = re.sub(r"<[^>]+>", "", text)
        resp = requests.post(
            api_url,
            json={"chat_id": TELEGRAM_CHANNEL_ID, "text": plain},
            timeout=20,
        )
    resp.raise_for_status()
    return resp.json()


def send_telegram_poll(question: str, options: list[str]) -> dict:
    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPoll"
    payload = {
        "chat_id": TELEGRAM_CHANNEL_ID,
        "question": question,
        "options": [{"text": opt} for opt in options],
        "is_anonymous": True,
    }
    resp = requests.post(api_url, json=payload, timeout=20)
    resp.raise_for_status()
    return resp.json()


def main() -> int:
    config = load_json(SOURCES_FILE, {})
    state = load_json(STATE_FILE, {"seen_urls": [], "last_run": None})
    seen_urls = set(state.get("seen_urls", []))

    feeds = config.get("feeds", [])
    max_posts = int(MAX_POSTS_OVERRIDE) if MAX_POSTS_OVERRIDE.isdigit() else int(config.get("max_posts_per_run", 2))
    min_score = int(config.get("min_score_to_publish", 7))
    if INCLUDE_POLL_ENV:
        include_poll = INCLUDE_POLL_ENV in ("1", "true", "yes")
    else:
        # On scheduled runs, send 1 interactive poll per day (evening run >= 16:00 UTC)
        include_poll = bool(config.get("include_poll_by_default", True)) and (
            datetime.now(timezone.utc).hour >= 16
        )

    print(f"[INFO] Checking {len(feeds)} RSS feeds (max_posts={max_posts}, include_poll={include_poll})...")
    candidates = collect_new_items(feeds, seen_urls)
    print(f"[INFO] Found {len(candidates)} new candidate items.")

    if not candidates:
        print("[INFO] Nothing new to publish.")
        return 0

    if not GEMINI_API_KEY:
        print("[ERROR] GEMINI_API_KEY is not set.")
        return 1

    if not DRY_RUN and (not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHANNEL_ID):
        print("[ERROR] TELEGRAM_BOT_TOKEN or TELEGRAM_CHANNEL_ID is not set.")
        return 1

    client = genai.Client(api_key=GEMINI_API_KEY)
    selected = select_top_reports(client, candidates, max_posts=max_posts, min_score=min_score)
    print(f"[INFO] Gemini selected {len(selected)} report(s) to publish.")

    published_items: list[dict] = []
    for item in selected:
        print(f"[INFO] Processing ({item['score']}/10): {item['title']}")
        full_text, og_image_url = fetch_article_and_image(item["url"], item["summary"])
        post_html = generate_persian_telegram_post(client, item, full_text)

        image_bytes = download_image_bytes(og_image_url) if og_image_url else None
        if not image_bytes:
            image_bytes = generate_editorial_cover_card(
                source=item["source"],
                category=item["category"],
                title_en=item["title"],
                score=item["score"],
            )

        if DRY_RUN:
            print("=" * 60)
            print(post_html)
            print("=" * 60)
        else:
            send_telegram_photo_or_message(post_html, image_bytes)
            print(f"[OK] Published with cover image to {TELEGRAM_CHANNEL_ID}")
            time.sleep(3)

        seen_urls.add(item["url"])
        published_items.append(item)

    if include_poll and published_items:
        poll = generate_interactive_poll(client, published_items[0])
        if poll:
            if DRY_RUN:
                print(f"[POLL] {poll['question']} -> {poll['options']}")
            else:
                send_telegram_poll(poll["question"], poll["options"])
                print(f"[OK] Published interactive poll to {TELEGRAM_CHANNEL_ID}")

    # Only mark actually published URLs as seen so great runner-up stories remain available for the next daily slot
    state["seen_urls"] = list(seen_urls)[-800:]
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    if not DRY_RUN:
        save_json(STATE_FILE, state)

    print(f"[DONE] Published {len(published_items)} post(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
