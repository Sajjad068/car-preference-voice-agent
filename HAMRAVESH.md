# راهنمای دیپلوی روی همروش (Hamravesh) — HW3

این راهنما مراحل کامل دیپلوی سرویس **ایجنت صوتی ترجیح خودرو (HW3)** را روی پلتفرم ابری **همروش (Hamravesh)** با استفاده از `Dockerfile` موجود در ریشه پروژه توضیح می‌دهد.

> **نکته مهم:** در محیط فعلی توسعه، Traceها و تست‌های زنده از اجرای **لوکال** تولید شده‌اند. فایل‌های `Dockerfile` و `.dockerignore` و این راهنما برای دیپلوی مستقیم و تکرارپذیر روی همروش آماده‌اند.

---

## ۱. پیش‌نیازها
- حساب کاربری فعال در پنل همروش (Hamravesh)
- مخزن Git شامل پوشه `HW3` (بدون فایل `.env` و بدون پوشه `data/`)
- کلید معتبر Gemini API (در متغیر محیطی تنظیم می‌شود؛ هرگز در گیت قرار نمی‌گیرد)

---

## ۲. ایجاد سرویس (App) جدید در همروش
1. وارد پنل همروش شوید و روی **«سرویس جدید» (New App)** کلیک کنید.
2. روش ساخت را **Git Repository** (یا اتصال به Docker Image) انتخاب کنید.
3. مخزن و شاخه (`master`) را متصل کنید.
4. نوع Build را **Dockerfile** و مسیر فایل را `Dockerfile` (و در صورت قرار داشتن پروژه در زیرپوشه `HW3/`، Build Context را `HW3`) تنظیم کنید.

---

## ۳. تنظیم پورت و Health Check
| تنظیم | مقدار پیشنهادی |
|---|---|
| **Port** | `8000` |
| **Health Check Path** | `/api/health` |
| **Expected HTTP Status** | `200` |
| **Initial Delay** | `15s` |
| **Interval** | `30s` |

> دستور اجرا داخل کانتینر: `uvicorn app.main:app --host 0.0.0.0 --port 8000`

---

## ۴. تنظیم Persistent Volume برای پایگاه داده SQLite و Traceها
برای اینکه داده‌های جدول‌های `phone_numbers`، `calls`، `car_preferences` و `eval_runs` با ری‌استارت یا دیپلوی مجدد از بین نروند:

1. در بخش **Volumes / دیسک پایدار (Persistent Disk)** یک Volume جدید با حجم مثلاً `1GB` بسازید.
2. مسیر Mount را روی `/app/data` قرار دهید.
3. (اختیاری) یک Volume کوچک دیگر یا همین پوشه برای نگهداری دائمی فایل‌های خروجی ارزیابی روی `/app/traces` متصل کنید.

---

## ۵. تنظیم متغیرهای محیطی (Environment Variables)
مقادیر زیر را در بخش **Environment / متغیرهای محیطی** پنل همروش اضافه کنید (کلید API را فقط به صورت **Secret** وارد کنید):

| نام متغیر | مقدار / توضیح |
|---|---|
| `GEMINI_API_KEY` | کلید API جمینی (**Secret** — هرگز در کد یا گیت قرار نگیرد) |
| `GEMINI_INTERACTIONS_URL` | `https://generativelanguage.googleapis.com/v1beta/interactions` |
| `GEMINI_MODEL` | `gemini-4-hydrogen` |
| `GEMINI_FALLBACK_MODELS` | `gemini-3-flash-preview` |
| `ACTIVE_PROMPT_VERSION` | `v1.1` |
| `DAILY_JOB_TIME` | `09:00` |
| `TIMEZONE` | `Asia/Tehran` |
| `DB_PATH` | `/app/data/hw3.db` |
| `ENABLE_SCHEDULER` | `true` (برای غیرفعال‌سازی موقت Job پس‌زمینه: `false`) |
| `HOST` | `0.0.0.0` |
| `PORT` | `8000` |

---

## ۶. بررسی صحت دیپلوی
پس از اتمام Build و اجرای کانتینر:
1. آدرس `https://<your-app-domain>/api/health` را باز کنید؛ خروجی باید شامل `"status": "ok"` و `"gemini_configured": true` باشد (کلید API هرگز در پاسخ برگردانده نمی‌شود).
2. آدرس اصلی `https://<your-app-domain>/` را باز کنید تا داشبورد فارسی RTL نمایش داده شود.
3. برای اطمینان از کارکرد میکروفون مرورگر (Web Speech API / MediaRecorder)، داشبورد حتماً باید روی **HTTPS** (ارائه‌شده توسط همروش) باز شود.
4. از تب **Eval و مقایسه پرامپت** می‌توانید اجرای ۴ کیس گفتاری و مقایسه `v1.0` با `v1.1` را مستقیماً تست کنید.

---

## ۷. عیب‌یابی سریع
- **خطای 503/Timeout از Gemini:** مدل پیش‌فرض ممکن است موقتاً شلوغ باشد؛ `GEMINI_FALLBACK_MODELS=gemini-3-flash-preview` به صورت خودکار استفاده می‌شود. همچنین بررسی کنید سرور خروجی همروش به `generativelanguage.googleapis.com` دسترسی دارد.
- **پاک شدن داده‌ها بعد از ری‌استارت:** مطمئن شوید Volume روی `/app/data` متصل است و `DB_PATH=/app/data/hw3.db` تنظیم شده است.
- **عدم باز شدن میکروفون در مرورگر:** دسترسی میکروفون را در تنظیمات مرورگر تایید کنید و از اتصال HTTPS استفاده کنید. در صورت نبود Web Speech API، دکمه «ضبط و ارسال فایل صوتی» صدا را مستقیماً به سرور می‌فرستد.
