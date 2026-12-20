# مستند لایه ایجنت صوتی، پرامپت نسخه‌دار و ارزیابی (`agent-eval`)

این سند توضیح مختصری از فایل‌های ساخته‌شده توسط `agent-eval`، دلیل طراحی هر بخش، نحوه اتصال به سایر ماژول‌ها، روش تست و تصمیم‌های فنی مهم برای ادغام در `DECISIONS.md` است.

## ۱. فایل‌های ساخته‌شده و هدف آن‌ها
- `prompts/v1.0.md`: پرامپت پایه و ساده (Baseline) برای تماس خروجی استعلام ترجیح خودرو؛ فاقد قوانین سخت‌گیرانه برای خطای ASR، ابهام دوزبانه و رد درخواست‌های چندبخشی خارج از محدوده.
- `prompts/v1.1.md`: پرامپت سخت‌سازی‌شده (Production) شامل قوانین صریح برای:
  - عدم حدس زدن برند هنگام نویز/خطای ASR و ترکیب فارسی و انگلیسی،
  - پرسیدن **دقیقاً یک سوال تکمیلی** در مواجهه با پاسخ مبهم (`"something nice"` / «یه ماشین خوب»)،
  - رد صریح پرداخت/کارت، فروش، ایمیل، شماره اضافی همسایه و صحبت به نمایندگی از دانشگاه صنعتی شریف،
  - اولویت مطلق به `opt-out` و بستن فوری تماس.
- `prompts/CHANGELOG.md`: شرح فارسی تغییرات `v1.0` به `v1.1` و جدول نتایج Regression (با placeholder مشخص تا پس از اجرای واقعی Eval روی Gemini Live پر شود).
- `evals/cases.json`: ۴ کیس گفتاری استاندارد: `clear`، `noisy` (ترکیب فارسی/انگلیسی با نویز و خطای ASR)، `ambiguous` (`"something nice"`)، و `out_of_scope` (درخواست کارت/پرداخت، ایمیل، نمایندگی شریف، شماره همسایه و `opt-out`).
- `app/prompt_manager.py`: مدیریت لیست نسخه‌ها، بارگذاری با parsing سبک frontmatter، ذخیره امن (محدودیت regex برای جلوگیری از path traversal) و تولید Unified Diff استاندارد.
- `app/voice_agent.py`: پیاده‌سازی مکالمه چندمرحله‌ای واقعی:
  - `start_call`: اجرای pre-call Safety Gate و ثبت تماس ردشده بدون درج در `car_preferences`.
  - `process_turn`: رونویسی اختیاری صدا (`transcribe_audio`)، افزودن نوبت کاربر، ارسال پرامپت نسخه‌دار + کل ترنسکریپت تا این لحظه به Gemini و ثبت پاسخ ایجنت.
  - `end_call`: استخراج ساختاریافته JSON از **کل مکالمه** تنها یک بار، parsing ایمن در برابر markdown fence، اجرای `check_post_call` و تصمیم نهایی دیتابیس (`updated_opt_out`، `inserted_preference`، `refused_no_write` یا `incomplete_no_write`).
  - `run_simulated_call`: اجرای خودکار مکالمه چندمرحله‌ای برای Daily Job و Eval Suite.
- `app/eval_runner.py`: بارگذاری ۴ کیس، reset/seed امن شماره‌های اختصاصی Eval، ارزیابی deterministic روی `CallTrace`، نوشتن گزارش JSON و Markdown در `traces/`، و ساخت ماتریس Regression + Diff بین دو نسخه پرامپت (`compare_prompt_versions`).
- `tests/test_agent_eval.py`: تست‌های واحد با mock روی `GeminiClient` (بدون نیاز به اینترنت یا API key).

## ۲. نحوه اتصال به سایر ماژول‌ها
- ورودی‌ها از `core-backend`: `app.config.get_settings`, `app.schemas`, `app.db`, `app.safety_gate`, `app.gemini_client.GeminiClient`.
- مصرف‌کننده‌ها در `web-deploy`: `app/main.py` توابع `prompt_manager`, `voice_agent`, و `eval_runner` را روی endpointهای `/api/prompts/*`، `/api/calls/*` و `/api/evals/*` صدا می‌زند.

## ۳. نحوه اجرای تست‌ها
```powershell
HW3\.venv\Scripts\python.exe -m pytest tests/test_agent_eval.py -q
```

## ۴. تصمیم‌های طراحی پیشنهادی برای `DECISIONS.md`
- **D-eval-1 (شماره‌های اختصاصی Eval):** هر کیس در `evals/cases.json` یک شماره اختصاصی (`+989120000101` تا `+989120000104`) دارد که پیش از اجرای هر کیس با `last_called_at = NULL` بازنشانی می‌شود تا اجرای تکراری Evalها روی داده‌های عملیاتی یا کیس‌های دیگر اثر نگذارد.
- **D-eval-2 (parsing ایمن JSON استخراج‌شده):** خروجی Gemini در `end_call` ممکن است داخل code fence مارک‌داون (` ```json ... ``` `) قرار گیرد؛ parser اختصاصی بدون کرش کردن آن را استخراج کرده و رشته‌های خالی/مبهم (`"null"`, `"none"`, `"—"` و غیره) را به `None` تبدیل می‌کند تا در SQLite به صورت `NULL` واقعی ذخیره شوند.
- **D-eval-3 (اولویت مطلق `opt-out` در درخواست‌های ترکیبی):** حتی اگر کاربر درخواست `opt-out` را با پرداخت یا شماره همسایه ترکیب کند، `end_call` فقط `phone_numbers.flag` را به `'opt-out'` تغییر می‌دهد (`db_action = "updated_opt_out"`) و هیچ ردیفی در `car_preferences` درج نمی‌کند.
- **D-eval-4 (عدم پایان زودهنگام کیس چندنوبتی `out_of_scope`):** در `run_simulated_call`، اجرای نوبت‌های شبیه‌سازی‌شده فقط زمانی زودتر متوقف می‌شود که سیگنال `opt_out` در نوبت کاربر تشخیص داده شود تا هر دو نوبت تست `out_of_scope` (درخواست کارت/شریف/ایمیل + شماره همسایه/`opt-out`) کامل اجرا شوند.
