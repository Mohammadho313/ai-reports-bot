import json
import os
import re
import sys
import html
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import feedparser
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from google.genai import types

BASE_DIR = Path(__file__).resolve().parent
SOURCES_FILE = BASE_DIR / "sources.json"
STATE_FILE = BASE_DIR / "state.json"

load_dotenv(BASE_DIR / ".env")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def clean_html_text(raw: str, max_chars: int = 3500) -> str:
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
    return text[:max_chars]


def fetch_article_text(url: str, fallback_summary: str) -> str:
    try:
        resp = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0 (compatible; AIReportsBot/1.0)"},
        )
        if resp.ok and "text/html" in resp.headers.get("Content-Type", ""):
            extracted = clean_html_text(resp.text, max_chars=6000)
            if len(extracted) > 250:
                return extracted
    except Exception as exc:
        print(f"[WARN] Could not fetch full page for {url}: {exc}")
    return clean_html_text(fallback_summary, max_chars=3000)


def collect_new_items(feeds: list[dict], seen_urls: set[str], per_feed_limit: int = 6) -> list[dict]:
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
            f"Summary: {item['summary'][:400]}\n"
        )
    catalog_text = "\n".join(numbered)

    prompt = f"""
You are the Chief Editor of a high-signal Persian Telegram channel focused on the most interesting AI research reports, safety/alignment disclosures, frontier model releases, and major technical breakthroughs.

Review the candidate items below and select at most {max_posts} of the MOST interesting, impactful, and high-signal reports.
Score each selected item from 1 to 10 (only include items with score >= {min_score}).
Avoid trivial announcements, minor bug fixes, or duplicate topics.

Return ONLY valid JSON matching this schema:
{{
  "selected": [
    {{
      "index": 0,
      "score": 9,
      "reason": "Short reason why this report is compelling"
    }}
  ]
}}

Candidates:
{catalog_text}
"""
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )

    try:
        data = json.loads(response.text)
    except Exception as exc:
        print(f"[ERROR] Failed to parse selection JSON: {exc}\nRaw: {response.text}")
        return []

    chosen: list[dict] = []
    for entry in data.get("selected", []):
        idx = entry.get("index")
        score = entry.get("score", 0)
        if isinstance(idx, int) and 0 <= idx < len(candidates) and score >= min_score:
            item = dict(candidates[idx])
            item["score"] = score
            item["reason"] = entry.get("reason", "")
            chosen.append(item)

    chosen.sort(key=lambda x: x["score"], reverse=True)
    return chosen[:max_posts]


def generate_persian_telegram_post(client: genai.Client, item: dict, full_text: str) -> str:
    prompt = f"""
شما سردبیر حرفه‌ای یک کانال تلگرام تخصصی فارسی درباره گزارش‌ها و پژوهش‌های مهم هوش مصنوعی هستید.
بر اساس اطلاعات زیر، یک پست تلگرامی **دقیق، خوانا، جذاب و حرفه‌ای** به زبان فارسی استاندارد (با رعایت نیم‌فاصله) بنویسید.

قوانین فرمت (بسیار مهم):
- فقط از تگ‌های HTML مجاز تلگرام استفاده کنید: <b> و <i> و <a href="..."> و <code>.
- از مارک‌داون مثل ** یا ## استفاده نکنید.
- طول پست بین ۱۸۰ تا ۲۸۰ کلمه باشد (مختصر ولی پرمغز).
- ساختار دقیق پست:
  1. یک تیتر قلاب‌دار و دقیق با یک ایموجی مرتبط داخل تگ <b>...</b>
  2. یک پاراگراف کوتاه «خلاصه سریع» (۲ تا ۳ خط)
  3. بخش <b>نکات کلیدی گزارش:</b> شامل ۳ تا ۴ بولت با علامت ▪️
  4. بخش <b>چرا مهم است؟</b> در ۲ خط
  5. در انتها ۳ تا ۴ هشتگ فارسی/انگلیسی مرتبط (مثلاً #هوش_مصنوعی #ایمنی_AI #گزارش_روز)
- لینک منبع را خودمان در انتها اضافه می‌کنیم، پس نیازی به نوشتن لینک نیست.
- هیچ ادعایی که در متن زیر نیست اضافه نکنید.

منبع: {item['source']}
عنوان اصلی: {item['title']}
متن/چکیده گزارش:
{full_text}
"""
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.4),
    )
    body = (response.text or "").strip()
    safe_url = html.escape(item["url"], quote=True)
    safe_source = html.escape(item["source"])
    footer = f'\n\n🔗 <a href="{safe_url}">مطالعه گزارش اصلی ({safe_source})</a>'
    return body + footer


def send_telegram_message(text: str) -> dict:
    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    resp = requests.post(api_url, json=payload, timeout=20)
    if not resp.ok:
        # Fallback without HTML if a malformed tag slipped through
        print(f"[WARN] HTML send failed ({resp.status_code}): {resp.text}. Retrying plain text...")
        plain = re.sub(r"<[^>]+>", "", text)
        resp = requests.post(
            api_url,
            json={"chat_id": TELEGRAM_CHANNEL_ID, "text": plain},
            timeout=20,
        )
    resp.raise_for_status()
    return resp.json()


def main() -> int:
    config = load_json(SOURCES_FILE, {})
    state = load_json(STATE_FILE, {"seen_urls": [], "last_run": None})
    seen_urls = set(state.get("seen_urls", []))

    feeds = config.get("feeds", [])
    max_posts = int(config.get("max_posts_per_run", 2))
    min_score = int(config.get("min_score_to_publish", 7))

    print(f"[INFO] Checking {len(feeds)} RSS feeds...")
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

    if GEMINI_API_KEY.startswith("AQ."):
        print("[INFO] Detected Vertex AI Express Mode API key (AQ.*).")
        client = genai.Client(vertexai=True, api_key=GEMINI_API_KEY)
    else:
        client = genai.Client(api_key=GEMINI_API_KEY)
    selected = select_top_reports(client, candidates, max_posts=max_posts, min_score=min_score)
    print(f"[INFO] Gemini selected {len(selected)} report(s) to publish.")

    published_count = 0
    for item in selected:
        print(f"[INFO] Processing ({item['score']}/10): {item['title']}")
        full_text = fetch_article_text(item["url"], item["summary"])
        post_html = generate_persian_telegram_post(client, item, full_text)

        if DRY_RUN:
            print("=" * 60)
            print(post_html)
            print("=" * 60)
        else:
            send_telegram_message(post_html)
            print(f"[OK] Published to {TELEGRAM_CHANNEL_ID}")

        seen_urls.add(item["url"])
        published_count += 1

    # Mark all scanned candidates as seen so rejected low-score items are not re-evaluated forever
    for item in candidates:
        seen_urls.add(item["url"])

    # Keep state file bounded to last 500 URLs
    state["seen_urls"] = list(seen_urls)[-500:]
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    if not DRY_RUN:
        save_json(STATE_FILE, state)

    print(f"[DONE] Published {published_count} post(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
