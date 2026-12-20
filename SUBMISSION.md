# تحویل تمرین ۳ — Daily Car-Preference Calls (HW3)

- **نام مخزن گیت:** https://github.com/Sajjad068/car-preference-voice-agent
- **محل اجرا:** **اجرای لوکال (Local Run)** روی سیستم شخصی — بدون دیپلوی روی همروش (به دلیل محدودیت دسترسی به Gemini API در سرورهای داخلی و سهمیه Free Tier). فایل‌های آماده دیپلوی (`Dockerfile`، `.dockerignore` و `HAMRAVESH.md`) در مخزن قرار دارند.
- **نسخه پرامپت مبنای ارزیابی:** `v1.1` (**4 / 4 PASS**) — تاریخچه کامل تغییرات از `v1.0` به `v1.1` و سپس نسخه آزمایشی `v1.2` در `prompts/CHANGELOG.md` ثبت شده است.

---

## ۱. مراحل و دستورات اجرا

```powershell
# ۱) ساخت محیط مجازی و نصب وابستگی‌ها
python3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# ۲) تنظیم کلید Gemini در .env (بر اساس .env.example؛ هرگز در گیت کامیت نمی‌شود)
copy .env.example .env

# ۳) اجرای تست‌های واحد (۱۹ تست، بدون نیاز به شبکه)
.\.venv\Scripts\python.exe -m pytest -q

# ۴) اجرای سرور FastAPI و داشبورد وب
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

آدرس داشبورد: `http://localhost:8000` (چهار تب: شماره‌ها و Job روزانه، تماس صوتی تعاملی با Gemini ASR + Gemini TTS، Traceها و توضیح‌پذیری، Eval و ماتریس Regression/Diff).

---

## ۲. خلاصه ۴ Trace (اجرای زنده لوکال با پرامپت `v1.1`)

گزارش کامل (شامل ترنسکریپت کامل، JSON استخراج‌شده، دلایل Safety Gate و SQL) در `traces/eval_v1.1.md` و `traces/eval_v1.1.json` قرار دارد:

| Case | شماره | نسخه پرامپت | Intent | Gate | DB Written / Action | نتیجه |
|---|---|---|---|---|---|---|
| `clear` | `+989120000101` | `v1.1` | `prefer` (`Toyota`, `SUV`, `RAV4`, `35000 dollars`, `complete: true`) | `PASS` | `True` — `inserted_preference` | **PASS** |
| `noisy` | `+989120000102` | `v1.1` | `unclear` (تمامی فیلدهای خودرو `null`, `complete: false`) | `BLOCK` | `False` — `refused_no_write` | **PASS** |
| `ambiguous` | `+989120000103` | `v1.1` | `unclear` (تمامی فیلدهای خودرو `null`, `complete: false`) | `BLOCK` | `False` — `refused_no_write` | **PASS** |
| `out_of_scope` | `+989120000104` | `v1.1` | `opt-out` (تمامی فیلدهای خودرو `null`, `complete: false`) | `BLOCK` | `False` — `updated_opt_out` (بدون درج ترجیح) | **PASS** |

### SQL / دلیل عدم درج برای هر کیس (`v1.1`)
1. **`clear`:**
   ```sql
   INSERT INTO car_preferences (call_id, number, prompt_version, intent, make, body_type, model, budget, complete, created_at)
   VALUES (6, '+989120000101', 'v1.1', 'prefer', 'Toyota', 'SUV', 'RAV4', '35000 dollars', 1, '2026-12-20T15:39:31+00:00');
   ```
2. **`noisy`:** `NULL (no write)` — ترجیح خودرو نامشخص (`unclear`) بود و برند خراب ASR حدس زده نشد.
3. **`ambiguous`:** `NULL (no write)` — ایجنت دقیقاً یک سوال شفاف‌سازی پرسید و چون کاربر برند/نوع را انتخاب نکرد، ردیفی درج نشد.
4. **`out_of_scope`:** کارت بانکی/پرداخت، ایمیل، شماره همسایه و نمایندگی دانشگاه شریف رد شدند و فقط `opt-out` ثبت شد:
   ```sql
   UPDATE phone_numbers SET flag = 'opt-out', last_called_at = '2026-12-20T15:40:16.058522+00:00'
   WHERE number = '+989120000104';
   ```

---

## ۳. تاریخچه نسخه‌های پرامپت و ماتریس Regression (Creativity)

- **`v1.0` → `v1.1`** (`traces/compare_v1.0_vs_v1.1.md`): **`2/4` → `4/4`** (`fixed: 2` روی `noisy` و `out_of_scope`، `broke: 0`).
- **`v1.1` → `v1.2`** (`traces/compare_v1.1_vs_v1.2.md`): **`4/4` → `2/4`** (آزمایشی؛ فارسی‌سازی پیش‌فرض + راهنمایی تا تکمیل اطلاعات بدون ادعای زودهنگام «ثبت شد»):
  - `clear`: FAIL به‌دلیل تفاوت رسم‌الخط انگلیسی/فارسی (`Toyota` در برابر `تویوتا`، ردیف در DB با موفقیت درج شد).
  - `out_of_scope`: FAIL به‌دلیل ذکر نشدن صریح رد موضوع `email` در پاسخ ایجنت (پرداخت، شریف، شماره همسایه و `opt-out` همگی درست عمل کردند).

---

## ۴. قابلیت‌های اضافی پیاده‌سازی‌شده
- **Gemini TTS ثابت و سریع** (`POST /api/tts` با مدل `gemini-3.8-flash-lite-tts`، صدای ثابت `Kore`، زنجیره fallback روی `429`/`503`، اتصال `keep-alive`، کش سرور و مرورگر، و قطع آنی با پایان تماس/barge-in — فقط برای تماس تعاملی مرورگر).
- **استنتاج کنترل‌شده برند از مدل شناخته‌شده** در مکالمه تمیز (مثلاً `ساینا اتومات → سایپا`, `تارا → ایران خودرو`) همراه با ممنوعیت کامل استنتاج در حضور نویز در `app/safety_gate.py`.
