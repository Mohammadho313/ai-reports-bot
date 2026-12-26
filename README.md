# ربات هوشمند انتشار گزارش‌های AI در تلگرام (با Gemini + GitHub Actions)

این پروژه به‌صورت کاملاً خودکار و **رایگان** (روی GitHub Actions و لایه رایگان Google AI Studio) منابع معتبر هوش مصنوعی را پایش می‌کند، بهترین گزارش‌ها را با **Gemini** انتخاب و به فارسی استاندارد خلاصه/ترجمه می‌کند و در کانال تلگرام شما منتشر می‌نماید.

---

## مراحل راه‌اندازی (۵ دقیقه)

### ۱. ساخت ربات تلگرام
1. در تلگرام به `@BotFather` پیام دهید و دستور `/newbot` را بفرستید.
2. نام و یوزرنیم ربات را انتخاب کنید و **`TELEGRAM_BOT_TOKEN`** را کپی کنید.
3. کانال تلگرام خود را بسازید و ربات را به‌عنوان **Admin** (با دسترسی *Post Messages*) به کانال اضافه کنید.
4. آیدی کانال را یادداشت کنید (مثلاً `@my_ai_reports`).

### ۲. دریافت کلید رایگان Gemini API
1. با همان حساب گوگل خود وارد [Google AI Studio](https://aistudio.google.com/apikey) شوید.
2. روی **Create API key** کلیک کنید و کلید **`GEMINI_API_KEY`** را کپی کنید.

### ۳. آپلود روی GitHub و فعال‌سازی اجرای خودکار (رایگان)
1. یک ریپوزیتوری (ترجیحاً Private) در GitHub بسازید و فایل‌های این پوشه را در آن آپلود/پوش کنید.
2. در ریپوزیتوری به مسیر زیر بروید:
   `Settings` ← `Secrets and variables` ← `Actions` ← `New repository secret`
3. این ۳ مقدار را اضافه کنید:
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHANNEL_ID` (مثلاً `@my_ai_reports`)
4. به تب **Actions** بروید، ورک‌فلو `Auto-Publish AI Reports to Telegram` را انتخاب کنید و برای تست اول روی **Run workflow** کلیک کنید.

---

## شخصی‌سازی کانال
- **تغییر منابع خبری/پژوهشی:** فایل `sources.json` را ویرایش کنید (اضافه/حذف RSS).
- **تغییر تعداد پست در هر اجرا یا سخت‌گیری فیلتر:** مقادیر `max_posts_per_run` و `min_score_to_publish` در `sources.json`.
- **تغییر لحن و قالب پست‌ها:** تابع `generate_persian_telegram_post` در فایل `bot.py`.
- **تست لوکال بدون ارسال به تلگرام:** فایل `.env.example` را به `.env` کپی کنید، `DRY_RUN=true` بگذارید و `python bot.py` را اجرا کنید.
