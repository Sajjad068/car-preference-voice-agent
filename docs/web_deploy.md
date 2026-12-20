# گزارش بخش web-deploy (HW3)

## چه ساخته شد و چرا
- **`app/main.py`:** سرور FastAPI مطابق دقیق قراردادهای `ARCHITECTURE.md §6` شامل چرخه عمر (`lifespan`) برای `init_db()` و مدیریت `APScheduler` با پرچم محیطی `ENABLE_SCHEDULER` (برای جلوگیری از ساخت ترد پس‌زمینه هنگام اجرای تست‌های خودکار). مسیر `/api/prompts/diff` قبل از `/api/prompts/{version}` ثبت شده تا تداخل مسیریابی رخ ندهد.
- **پشتیبانی دوگانه از `POST /api/calls/{call_id}/turn`:** هم بدنه JSON (`{transcript: "..."}`) و هم آپلود فایل صوتی `multipart/form-data` (فیلد `audio`) را دریافت می‌کند و بدون مسدود کردن event loop از طریق `run_in_threadpool` به `voice_agent.process_turn` می‌فرستد.
- **داشبورد تک‌صفحه‌ای RTL فارسی (`app/static/index.html`, `styles.css`, `app.js`):** طراحی مدرن با پشتیبانی تم تیره/روشن و ۴ تب مجزا:
  1. شماره‌ها، افزودن/تغییر flag، اجرای دستی Daily Job، لاگ `job_runs` و جدول `car_preferences` (نمایش `—` برای `NULL`).
  2. تماس صوتی با Web Speech API (`fa-IR` / `en-US`)، fallback ضبط صوت `MediaRecorder` و ارسال به سرور، پخش صوتی TTS، ورودی متنی کمکی و نمایش نتیجه نهایی (Intent، Gate، SQL).
  3. نمایشگر Traceها و توضیح‌پذیری با فیلتر منبع (`interactive` / `daily_job` / `eval`) و مشاهده ترنسکریپت کامل، Intent JSON، دلایل Safety Gate و SQL واقعی.
  4. اجرای Eval Suite روی ۴ کیس، جدول `eval_runs`، مقایسه دو نسخه پرامپت با ماتریس Regression رنگی و Unified Diff.
- **امنیت و پایداری UI:** تمام رشته‌های دریافتی از API (ترنسکریپت، SQL، diff، پیام خطا) قبل از درج در DOM با `escapeHtml()` پاک‌سازی می‌شوند (جلوگیری از XSS). خطاها هیچ‌گاه به صورت خاموش نادیده گرفته نمی‌شوند و با Toast/Banner فارسی نمایش داده می‌شوند. کلید API هرگز در `/api/health` یا لاگ‌ها چاپ نمی‌شود.
- **داکرایز و مستندات:** `Dockerfile` (مبتنی بر `python:3.12-slim`)، `.dockerignore` (حذف `.env`، `data/`، `traces/`، `.venv/`)، راهنمای دیپلوی روی همروش در `HAMRAVESH.md` و `README.md`.

## نحوه اتصال به لایه‌های دیگر
- تمام endpointها مستقیماً به توابع قراردادی `app.config`، `app.db`، `app.schemas`، `app.scheduler`، `app.prompt_manager`، `app.voice_agent` و `app.eval_runner` متصل هستند.

## نحوه اجرا و بررسی
- بررسی سینتکس پایتون: `python -m py_compile app/main.py`
- بررسی سینتکس جاوااسکریپت: `node --check app/static/app.js`
- اجرای سرور: `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- بررسی سلامت: `GET /api/health`

## تصمیم‌های پیشنهادی برای ثبت در `DECISIONS.md` (D-log)
- **کنترل زمان‌بند با `ENABLE_SCHEDULER`:** فعال بودن APScheduler به صورت پیش‌فرض `true` است و با مقدار `false` در تست‌ها و دیباگ غیرفعال می‌شود تا ترد اضافه تولید نشود.
- **پشتیبانی دوگانه `audio` و `transcript` در یک endpoint:** برای یکسان ماندن قرارداد `POST /api/calls/{call_id}/turn`، سرور نوع `Content-Type` را بررسی کرده و هم آپلود صوتی `MediaRecorder` و هم متن مستقیم یا Web Speech API را مدیریت می‌کند.
- **عدم فاش‌سازی کلید در `/api/health`:** فقط مقدار بولی `gemini_configured` و نام مدل پیش‌فرض برگردانده می‌شود.
- **پاک‌سازی `.dockerignore`:** فایل‌های `.env` و پوشه‌های `data/` و `traces/` از ایمیج داکر حذف می‌شوند و در همروش روی Volume پایدار (`/app/data`) سوار می‌شوند.
- **ترتیب مسیرهای پرامپت:** `/api/prompts/diff` قبل از `/api/prompts/{version}` تعریف شده است تا `diff` به عنوان نسخه تفسیر نشود.
