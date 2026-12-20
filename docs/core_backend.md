# مستند لایه `core-backend`

## چه چیزهایی ساخته شد؟
تمام ماژول‌های زیربنایی بک‌اند HW3 مطابق قرارداد `ARCHITECTURE.md §4` و `§5`:

- `requirements.txt`: وابستگی‌های پایتون (`fastapi`, `uvicorn[standard]`, `pydantic`, `apscheduler`, `httpx`, `python-multipart`, `python-dotenv`, `tzdata`, `pytest`).
- `app/__init__.py`: معرفی پکیج `app`.
- `app/config.py`: کلاس `Settings` و تابع `get_settings()` با بارگذاری امن `HW3/.env` (بدون `override` روی متغیرهای محیطی تست‌ها و بدون کش‌کردن تا `monkeypatch` در تست‌ها درست کار کند).
- `app/schemas.py`: مدل‌های Pydantic شامل `TranscriptTurn`، `ExtractedIntent`، `GateResult`، `CallTrace`، `EvalCaseResult` و `RegressionCell`.
- `app/db.py`: مدیریت SQLite (`phone_numbers`, `job_runs`, `calls`, `car_preferences`, `eval_runs`) با فعال‌سازی `PRAGMA foreign_keys = ON`، seed اولیه **فقط** در صورت خالی‌بودن جدول `phone_numbers`، تبدیل مقادیر خالی به `NULL` واقعی و تولید `sql_preview` خوانا برای Traceها.
- `app/safety_gate.py`:
  - `check_pre_call`: بررسی نبود شماره، نبود در لیست، `opt-out`، `answered` و تماس‌گرفته‌شدن در همان روز.
  - `detect_out_of_scope`: تشخیص دوزبانه (فارسی/انگلیسی) برای `opt-out`، پرداخت/کارت، فروش، ایمیل، شماره اضافی (شامل شماره همسایه و الگوی شماره تلفن)، و صحبت به نمایندگی از دانشگاه شریف.
  - `check_post_call`: تطبیق شماره، اسکن **فقط نوبت‌های کاربر** (تا پیام رد مودبانه ایجنت false positive ندهد)، جلوگیری از حدس‌زدن برند در ورودی‌های noisy/ASR (بدون fuzzy matching)، و مسدودکردن `opt-out` / `unclear` / `none` / `incomplete` از درج در `car_preferences`.
- `app/gemini_client.py`: کلاینت HTTP برای Gemini Interactions API (`v1beta/interactions`) با هدر `x-goog-api-key`، استخراج متن از `steps` دارای `type == "model_output"`، fallback خودکار روی `429`/`503`/timeout (از `gemini-4-hydrogen` به `gemini-3-flash-preview`)، ثبت `last_model_used`، و متد `transcribe_audio` با ارسال inline base64 (بدون جعل پاسخ در خطا).
- `app/scheduler.py`: اجرای Daily Job با قفل جلوگیری از تداخل هم‌زمان، بررسی مجدد `check_pre_call` پیش از هر تماس، Import تنبل `app.voice_agent` و زمان‌بندی روزانه با `APScheduler` بر اساس `DAILY_JOB_TIME` و `TIMEZONE`.
- `tests/test_core.py`: تست‌های واحد مستقل (بدون نیاز به شبکه و API key).

## چطور به بقیه بخش‌ها متصل می‌شود؟
- `agent-eval` از `config`، `schemas`، `db`، `safety_gate` و `gemini_client` استفاده می‌کند.
- `web-deploy` در `lifespan` سرور FastAPI توابع `db.init_db()` و `scheduler.start_scheduler()` / `stop_scheduler()` را فراخوانی کرده و endpointهای CRUD/Job/Call/Trace را به این لایه وصل می‌کند.
- `scheduler.run_daily_job` به صورت تنبل `app.voice_agent.run_simulated_call` را صدا می‌زند (و پارامتر اختیاری `call_runner` برای تست واحد دارد).

## نحوه اجرای تست‌ها
```powershell
HW3\.venv\Scripts\python.exe -m pytest tests/test_core.py -q
```

## پیشنهاد برای ثبت در `DECISIONS.md`
- **تطبیق برند بدون fuzzy matching در Safety Gate:** برای جلوگیری از ثبت برند حدس‌زده‌شده در ورودی‌های noisy/ASR (مثل `Toyoda` به جای `Toyota`)، فقط معادل‌های دقیق فارسی/انگلیسی برندها پذیرفته می‌شوند.
- **اسکن فقط نوبت‌های کاربر در `check_post_call`:** پیام رد مودبانه ایجنت (مثلاً «درباره پرداخت صحبت نمی‌کنم») نباید خطای کاذب خارج از محدوده تولید کند.
- **ساخت تازه `Settings` در `get_settings()`:** استفاده نکردن از `lru_cache` روی `get_settings()` باعث می‌شود تست‌ها بتوانند `DB_PATH` و سایر متغیرها را با `monkeypatch` بدون نشت حالت تغییر دهند.
- **جستجوی دومرحله‌ای / Fallback سریع مدل:** `gemini_client` کلید را هرگز در پیام‌های خطا لاگ نمی‌کند و پس از `503`/timeout در مدل اصلی (`gemini-4-hydrogen`) بلافاصله به `gemini-3-flash-preview` سوییچ کرده و نام مدل واقعی را در `last_model_used` نگه می‌دارد.
