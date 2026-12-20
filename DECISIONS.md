# دفترچه تصمیمات معماری (DECISIONS) — HW3

این فایل فقط تصمیمات مهم فنی و معماری را با گزینه‌ها، دلیل انتخاب و هزینه تغییر مستند می‌کند.

## D1: انتخاب استک فنی بک‌اند و داشبورد
- **Decision:** با چه استکی سرور، دیتابیس، زمان‌بند روزانه و داشبورد وب را پیاده‌سازی کنیم؟
- **Options:**
  1. `Python (FastAPI + SQLite + APScheduler + HTML/CSS/JS ساده)` — سریع، خوانا برای تمرین دانشگاهی، بدون build step اضافی و عالی برای دیپلوی روی همروش.
  2. `Node.js / TypeScript (Express + SQLite + node-cron + React)` — قوی اما نیازمند pipeline بیلد و پیچیدگی اضافی برای این تمرین کوچک.
  3. `Streamlit` — خیلی سریع برای دمو، اما کنترل ضعیف روی API، ضبط صوت مرورگر و زمان‌بند پس‌زمینه.
- **Chosen:** گزینه ۱ (`FastAPI + SQLite + APScheduler + HTML/CSS/JS`) با تایید سجاد؛ ساده، استاندارد، کم‌وابستگی و کاملاً سازگار با `Dockerfile`.
- **To switch:** برای رفتن به Node/TS باید تمام پوشه `app/` و `requirements.txt` با `package.json` و ماژول‌های Express بازنویسی شود؛ اما اسکیمای SQLite و فایل‌های `prompts/` بدون تغییر می‌مانند.

## D2: روش اتصال به Gemini API
- **Decision:** چگونه با مدل Gemini ارتباط بگیریم؟
- **Options:**
  1. `HTTP مستقیم با endpoint v1beta/interactions و هدر x-goog-api-key` — مطابق دقیق نمونه‌کد ارسالی سجاد، بدون وابستگی به نسخه خاص SDK و قابل کنترل برای retry/fallback.
  2. `google-genai Python SDK` — راحت‌تر، اما ممکن است با پارامترهای نسخه بتای `interactions` ناهماهنگ شود.
  3. `Mock / فقط شبیه‌سازی محلی` — بدون هزینه و سریع، اما نیازمندی «Gemini runs the call» را برآورده نمی‌کند.
- **Chosen:** گزینه ۱ (با پشتیبانی از `GEMINI_MODEL=gemini-4-hydrogen`، backoff روی `429`/`503` و لیست مدل‌های fallback در `.env`).
- **To switch:** فقط کافی است بدنه متدهای `generate_text` و `transcribe_audio` در `app/gemini_client.py` تغییر کند؛ بقیه کد هیچ وابستگی مستقیمی به فرمت HTTP گوگل ندارد.

## D3: پیاده‌سازی کانال صوتی (Voice Channel)
- **Decision:** چگونه امکان صحبت کردن کاربر، ترنسکریپت و پاسخ صوتی را پیاده‌سازی کنیم؟
- **Options:**
  1. `داشبورد وب با Web Speech API + fallback ضبط صدا (MediaRecorder -> Gemini Transcribe) + پخش پاسخ صوتی با SpeechSynthesis` — نیاز به سرور SIP/VoIP ندارد، در مرورگر کار می‌کند و با متن PDF (که جلسه صوتی Gemini را می‌پذیرد) کاملاً منطبق است.
  2. `سرویس تلفنی واقعی (Twilio / Kavenegar Voice)` — واقعی‌تر اما نیازمند حساب پولی، شماره تلفن و webhook عمومی.
  3. `فقط CLI متنی` — ساده ولی قابلیت صوتی خواسته‌شده در تمرین را پوشش نمی‌دهد.
- **Chosen:** گزینه ۱؛ هم تعامل صوتی واقعی در مرورگر را می‌دهد و هم امکان اجرای تکرارپذیر ۴ کیس Eval و Daily Job را حفظ می‌کند.
- **To switch:** می‌توان یک webhook مثل Twilio را در `app/main.py` اضافه کرد که همان توابع `start_call`, `process_turn`, `end_call` در `app/voice_agent.py` را صدا بزند.

## D4: معماری Safety Gate (دفاع دولایه)
- **Decision:** کجا قواعد ایمنی (لیست مجاز، opt-out، عدم حدس، رد پرداخت/ایمیل/شماره اضافی/شریف) اعمال شوند؟
- **Options:**
  1. `دفاع دولایه: هم دستورالعمل در پرامپت + هم Gate کدنویسی‌شده قطعی قبل و بعد از تماس (app/safety_gate.py)` — حتی اگر LLM خطا کند، کد قطعی اجازه درج ردیف نامعتبر یا تماس غیرمجاز را نمی‌دهد.
  2. `فقط در پرامپت سیستم` — شکننده و مستعد prompt injection و خطای مدل.
  3. `فقط چک دیتابیس قبل از تماس` — موارد حین/پس از مکالمه (مثل پرداخت یا حدس برند در نویز) را نمی‌گیرد.
- **Chosen:** گزینه ۱؛ یک ایجنت قابل اعتماد (AI-Native) هیچ‌وقت نباید تنها به پرامپت متکی باشد و `safety_gate.py` توضیح‌پذیری (`gate_reasons`) را هم تضمین می‌کند.
- **To switch:** برای سخت‌گیرانه‌تر یا منعطف‌تر کردن قواعد (مثلاً افزودن یک دسته refusal جدید)، فقط لیست قواعد و regexها در `app/safety_gate.py` به‌روز می‌شود.

## D5: قابلیت خلاقیت (Creativity - 0.10)
- **Decision:** چه ایده‌ای برای امتیاز خلاقیت اضافه شود؟
- **Options:**
  1. `مقایسه نسخه‌های پرامپت (Diff + ماتریس Regression روی ۴ کیس Eval)` — مستقیم به نیازمندی «Write which eval cases it fixed and which it broke» عمق می‌دهد و برای دیباگ سیستم واقعی ضروری است.
  2. `تماس صوتی زنده مرورگر` — به‌عنوان بخشی از کانال صوتی در پروژه وجود دارد.
  3. `نرمال‌سازی فازی برندهای فارسی/انگلیسی` — مفید اما بدون ریسک اشتباه حدس برند نیست.
- **Chosen:** گزینه ۱ با تایید سجاد (همراه با `v1.0.md` و `v1.1.md` واقعی و نمایش Diff + وضعیت `fixed`/`broke` در داشبورد).
- **To switch:** برای افزودن ایده‌های جدید، می‌توان یک تب یا analyzer مستقل کنار `app/eval_runner.py` اضافه کرد.

## D6: نحوه ذخیره مقادیر خالی در SQLite
- **Decision:** فیلدهای استخراج‌نشده در `car_preferences` (مثل `budget` یا `model`) چطور ذخیره شوند؟
- **Options:**
  1. `NULL` در SQLite و نمایش `—` در داشبورد — استاندارد SQL، تفکیک شفاف بین «مقدار ندارد» و «متن خالی».
  2. رشته خالی `""` — در کوئری‌های SQL گمراه‌کننده است.
- **Chosen:** گزینه ۱ (`NULL` در SQLite).
- **To switch:** در `app/db.py` (`insert_car_preference`) و `app/schemas.py` می‌توان `None` را به `""` تبدیل کرد.

## D7: نگهداری پرامپت‌ها به صورت فایل Markdown
- **Decision:** پرامپت‌ها کجا و با چه فرمتی نگه‌داری شوند؟
- **Options:**
  1. فایل‌های نسخه‌دار `prompts/v1.0.md`, `prompts/v1.1.md` + `prompts/CHANGELOG.md` — قابل diff با Git، خوانا برای انسان و مطابق مستقیم با متن PDF («Keep the prompt in a file»).
  2. ذخیره در جدول SQLite — diff و review در Git سخت می‌شود.
- **Chosen:** گزینه ۱.
- **To switch:** فقط توابع `load_prompt`/`save_prompt` در `app/prompt_manager.py` تغییر می‌کنند.
