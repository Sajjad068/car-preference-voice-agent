# ایجنت صوتی استعلام ترجیح خودرو — HW3

پروژه تمرین ۳ درس **AI-Native Systems Design (دانشگاه صنعتی شریف)**: یک ایجنت صوتی خروجی (Outbound Voice Agent) مبتنی بر **Gemini Interactions API** که روزی یک بار با شماره‌های مجاز تماس می‌گیرد، در یک مکالمه چندمرحله‌ای ترجیح خودروی کاربر را استعلام می‌کند، پس از پایان تماس شیء تایپ‌شده (`ExtractedIntent`) را از **کل مکالمه** استخراج می‌کند و در صورت عبور از **Safety Gate** دقیقاً یک ردیف در پایگاه داده SQLite ذخیره می‌کند.

---

## معماری و جریان داده

```text
eligible numbers → daily schedule → call → speech → transcript → spoken reply
→ (repeat) → extract intent from whole conversation → safety gate → save to DB or refuse
```

- **سرور API و داشبورد:** `app/main.py` (FastAPI) + داشبورد فارسی RTL در `app/static/`
- **هسته بک‌اند:** `app/config.py`, `app/schemas.py`, `app/db.py`, `app/safety_gate.py`, `app/gemini_client.py`, `app/scheduler.py`
- **ایجنت، پرامپت نسخه‌دار و ارزیابی:** `app/prompt_manager.py`, `app/voice_agent.py`, `app/eval_runner.py`, `prompts/`, `evals/cases.json`
- **پایگاه داده:** SQLite (`data/hw3.db`) — مقادیر خالی با `NULL` ذخیره و در داشبورد با `—` نمایش داده می‌شوند.
- **ویژگی خلاقیت (Creativity):** مقایسه خودکار نسخه‌های پرامپت (`v1.0` در برابر `v1.1`) با **Unified Diff** و **ماتریس Regression** روی ۴ کیس Eval (`clear`, `noisy`, `ambiguous`, `out_of_scope`).

---

## اجرای لوکال (Quickstart)

> **توضیح اجرای لوکال در برابر همروش:** تمام Traceها و ارزیابی‌های ثبت‌شده در این پروژه از اجرای **لوکال** روی سیستم تولید شده‌اند. فایل‌های `Dockerfile` و راهنمای گام‌به‌گام [`HAMRAVESH.md`](./HAMRAVESH.md) برای دیپلوی ابری روی همروش نیز آماده است.

### ۱. ایجاد محیط مجازی و نصب وابستگی‌ها (Windows PowerShell)
```powershell
cd "d:\CE\AI Native\HW3"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### ۲. تنظیم فایل `.env`
فایل `.env` را در ریشه `HW3/` بسازید (این فایل در `.gitignore` است و هرگز کامیت نمی‌شود):
```env
GEMINI_API_KEY=<YOUR_KEY_HERE>
GEMINI_INTERACTIONS_URL=https://generativelanguage.googleapis.com/v1beta/interactions
GEMINI_MODEL=gemini-4-hydrogen
GEMINI_FALLBACK_MODELS=gemini-3-flash-preview
ACTIVE_PROMPT_VERSION=v1.1
DAILY_JOB_TIME=09:00
TIMEZONE=Asia/Tehran
DB_PATH=data/hw3.db
ENABLE_SCHEDULER=true
```

### ۳. اجرای سرور FastAPI و داشبورد
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
سپس آدرس زیر را در مرورگر باز کنید:
- داشبورد وب: `http://127.0.0.1:8000/`
- بررسی سلامت سرویس: `http://127.0.0.1:8000/api/health`
- مستندات تعاملی Swagger API: `http://127.0.0.1:8000/docs`

---

## اجرای تست‌ها
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

---

## اجرای با Docker
```bash
docker build -t hw3-voice-agent .
docker run --rm -p 8000:8000 \
  -e GEMINI_API_KEY="<YOUR_KEY_HERE>" \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/traces:/app/traces" \
  hw3-voice-agent
```

---

## بخش‌های داشبورد وب
1. **شماره‌ها و Job روزانه:** مدیریت جدول `phone_numbers` (`eligible` / `answered` / `opt-out`)، افزودن شماره، اجرای دستی Daily Job، مشاهده `job_runs` و جدول `car_preferences`.
2. **تماس صوتی (Voice Call):** شروع تماس با شماره انتخابی یا دلخواه (تست رد شماره خارج از لیست)، میکروفون با Web Speech API (`fa-IR` / `en-US`) + fallback ضبط صوت `MediaRecorder` با آپلود `multipart/form-data` برای ترنسکرایب Gemini، پخش صوتی پاسخ ایجنت (TTS)، ورودی متنی کمکی و نمایش نتیجه نهایی (Intent، Gate، SQL).
3. **Traceها و توضیح‌پذیری:** لیست همه تماس‌ها (`daily_job` / `interactive` / `eval`) با فیلتر، نمایش ترنسکریپت کامل، Intent JSON، نتیجه Safety Gate، و دستور SQL واقعی اجراشده یا دلیل عدم درج.
4. **Eval و مقایسه پرامپت (Creativity):** اجرای Eval Suite روی ۴ کیس گفتاری، مشاهده وضعیت `pass`/`fail`، ماتریس Regression (`fixed` / `broke` / `pass_unchanged` / `fail_unchanged`) و Unified Diff پرامپت‌ها.

---

## مستندات و لینک‌های مرتبط
- [`SPEC_SUMMARY.md`](./SPEC_SUMMARY.md) — خلاصه مشخصات تمرین و تصمیم‌های تاییدشده
- [`ARCHITECTURE.md`](./ARCHITECTURE.md) — معماری سیستم، اسکیمای SQLite و قرارداد رابط‌ها
- [`DECISIONS.md`](./DECISIONS.md) — لاگ تصمیم‌های فنی (D-log)
- [`HAMRAVESH.md`](./HAMRAVESH.md) — راهنمای گام‌به‌گام دیپلوی روی همروش
- [`prompts/CHANGELOG.md`](./prompts/CHANGELOG.md) — تاریخچه تغییرات نسخه‌های پرامپت
- [`traces/`](./traces/) — گزارش‌های Trace و مقایسه نسخه‌های پرامپت
