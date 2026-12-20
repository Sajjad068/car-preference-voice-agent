# معماری سیستم (ARCHITECTURE) — HW3

این سند معماری، جریان داده، قرارداد رابط‌ها (Interface Contracts)، ساختار فایل‌ها و نگاشت نیازمندی به فایل را قبل از شروع کار موازی Workerها تعریف می‌کند.

## ۱. نمودار معماری و جریان داده

```mermaid
flowchart TD
    UI["داشبورد وب (HTML/JS/CSS)<br/>لیست شماره‌ها | تماس صوتی | Traceها | Eval Diff"]
    API["FastAPI Server<br/>app/main.py"]
    SCH["APScheduler Daily Job<br/>app/scheduler.py"]
    VA["Voice Agent & Intent Extractor<br/>app/voice_agent.py"]
    PM["Prompt Manager & Diff<br/>app/prompt_manager.py"]
    PR["prompts/v1.0.md, v1.1.md"]
    SG["Safety Gate<br/>app/safety_gate.py"]
    GEM["Gemini Interactions Client<br/>app/gemini_client.py"]
    EV["Eval Runner & Regression Matrix<br/>app/eval_runner.py"]
    DB[("SQLite<br/>data/hw3.db")]
    TR["traces/<br/>گزارش Traceها و Diff"]

    UI <--> API
    API --> DB
    API --> SCH
    SCH --> SG
    SCH --> VA
    API --> VA
    VA --> PM
    PM --> PR
    VA --> GEM
    VA --> SG
    VA --> DB
    API --> EV
    EV --> VA
    EV --> PM
    EV --> TR
    EV --> DB
```

## ۲. ساختار پوشه‌ها و مالکیت فایل‌ها (جلوگیری از تداخل)

| Worker | فایل‌های تحت مالکیت | مسئولیت اصلی |
|---|---|---|
| **core-backend** | `requirements.txt`, `app/__init__.py`, `app/config.py`, `app/schemas.py`, `app/db.py`, `app/safety_gate.py`, `app/gemini_client.py`, `app/scheduler.py`, `tests/test_core.py` | تنظیمات، اسکیماها، SQLite، Safety Gate پیش و پس از تماس، کلاینت Gemini Interactions API، Daily Job با APScheduler |
| **agent-eval** | `prompts/v1.0.md`, `prompts/v1.1.md`, `prompts/CHANGELOG.md`, `evals/cases.json`, `app/prompt_manager.py`, `app/voice_agent.py`, `app/eval_runner.py`, `tests/test_agent_eval.py` | پرامپت‌های نسخه‌دار و Diff، منطق مکالمه چندمرحله‌ای، استخراج Intent از کل مکالمه، اجرای ۴ کیس Eval و تولید Trace و ماتریس Regression |
| **web-deploy** | `app/main.py`, `app/static/index.html`, `app/static/styles.css`, `app/static/app.js`, `Dockerfile`, `.dockerignore`, `HAMRAVESH.md`, `README.md` | FastAPI API، داشبورد RTL و تمیز، تماس صوتی زنده مرورگر، نمایشگر Trace و Diff، داکرایز و راهنمای همروش |
| **verifier** | (بدون تغییر کد — فقط تست و گزارش) | بررسی مستقل انطباق با `SPEC_SUMMARY.md`، اجرای تست‌ها و گزارش شکاف‌ها به مالک هر فایل |

## ۳. نگاشت نیازمندی به فایل

| نیازمندی (SPEC_SUMMARY) | فایل(های) پیاده‌سازی |
|---|---|
| لیست شماره‌ها و `flag` (`eligible`/`answered`/`opt-out`) | `app/db.py`, `app/schemas.py`, `app/main.py`, `app/static/app.js` |
| Daily job و عدم تماس مجدد همان روز | `app/scheduler.py`, `app/safety_gate.py`, `app/db.py` |
| کانال صوتی چندمرحله‌ای (speech → transcript → reply) | `app/gemini_client.py`, `app/voice_agent.py`, `app/main.py`, `app/static/app.js` |
| استخراج Intent تایپ‌شده از کل مکالمه و درج در SQLite | `app/schemas.py`, `app/voice_agent.py`, `app/db.py` |
| Safety Gate (لیست، opt-out، بدون حدس، رد موارد خارج از محدوده) | `app/safety_gate.py` |
| پرامپت نسخه‌دار و لاگ تغییرات | `prompts/v1.0.md`, `prompts/v1.1.md`, `prompts/CHANGELOG.md`, `app/prompt_manager.py` |
| ۴ کیس Eval و Traceهای کامل | `evals/cases.json`, `app/eval_runner.py`, `traces/` |
| خلاقیت: Diff و ماتریس Regression نسخه‌های پرامپت | `app/prompt_manager.py`, `app/eval_runner.py`, `app/static/app.js` |
| دیپلوی روی همروش + داکر | `Dockerfile`, `.dockerignore`, `HAMRAVESH.md` |

## ۴. اسکیمای SQLite (`app/db.py`)

۱. **`phone_numbers`**:
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `number` TEXT UNIQUE NOT NULL
- `label` TEXT (اختیاری؛ نام مستعار/توضیح برای نمایش)
- `flag` TEXT NOT NULL CHECK(`flag` IN (`'eligible'`, `'answered'`, `'opt-out'`))
- `last_called_at` TEXT (ISO-8601 UTC یا NULL)
- `created_at` TEXT NOT NULL

۲. **`job_runs`**:
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `run_at` TEXT NOT NULL
- `trigger_type` TEXT NOT NULL (`'scheduled'` | `'manual'`)
- `eligible_count` INTEGER NOT NULL
- `called_count` INTEGER NOT NULL
- `skipped_count` INTEGER NOT NULL
- `summary` TEXT NOT NULL

۳. **`calls`** (ذخیره کامل Trace برای Explainability):
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `phone_number_id` INTEGER (NULL اگر شماره خارج از لیست باشد)
- `number` TEXT NOT NULL
- `source` TEXT NOT NULL (`'daily_job'` | `'interactive'` | `'eval'`)
- `eval_case_id` TEXT (NULL یا `'clear'`|`'noisy'`|`'ambiguous'`|`'out_of_scope'`)
- `prompt_version` TEXT NOT NULL
- `status` TEXT NOT NULL (`'in_progress'` | `'completed'` | `'refused'`)
- `transcript_json` TEXT NOT NULL (آرایه JSON از `{turn_index, role, text, source_modality, timestamp}`)
- `intent_json` TEXT (JSON از `ExtractedIntent` یا NULL)
- `gate_passed` INTEGER (0/1)
- `gate_reasons_json` TEXT NOT NULL (آرایه JSON از رشته‌ها)
- `db_row_written` INTEGER NOT NULL DEFAULT 0
- `db_action` TEXT NOT NULL (مثال: `'inserted_preference'`, `'updated_opt_out'`, `'refused_no_write'`, `'incomplete_no_write'`)
- `db_reason` TEXT NOT NULL
- `sql_preview` TEXT (دستور SQL واقعی اجراشده یا NULL)
- `started_at` TEXT NOT NULL
- `ended_at` TEXT

۴. **`car_preferences`**:
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `call_id` INTEGER NOT NULL UNIQUE REFERENCES `calls(id)`
- `number` TEXT NOT NULL
- `prompt_version` TEXT NOT NULL
- `intent` TEXT NOT NULL CHECK(`intent` IN (`'prefer'`, `'none'`, `'opt-out'`, `'unclear'`))
- `make` TEXT (NULL اگر مشخص نباشد)
- `body_type` TEXT (NULL اگر مشخص نباشد)
- `model` TEXT (NULL اگر مشخص نباشد)
- `budget` TEXT (NULL اگر مشخص نباشد)
- `complete` INTEGER NOT NULL CHECK(`complete` IN (0, 1))
- `created_at` TEXT NOT NULL

۵. **`eval_runs`** (برای تاریخچه و ماتریس Regression):
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `run_group_id` TEXT NOT NULL
- `prompt_version` TEXT NOT NULL
- `case_id` TEXT NOT NULL
- `call_id` INTEGER REFERENCES `calls(id)`
- `passed` INTEGER NOT NULL
- `failure_reason` TEXT
- `executed_at` TEXT NOT NULL

## ۵. قرارداد دقیق توابع و رابط‌ها (Interface Contracts)

### `app/config.py`
- `class Settings`: مقادیر `gemini_api_key`, `gemini_model`, `gemini_fallback_models: list[str]`, `gemini_interactions_url`, `daily_job_time`, `timezone`, `db_path`, `host`, `port`, `active_prompt_version` (پیش‌فرض `"v1.1"`), `prompts_dir`, `traces_dir`.
- `get_settings() -> Settings` (خواندن `.env` بدون کتابخانه سنگین یا با `python-dotenv`).

### `app/schemas.py`
- `PhoneFlag = Literal["eligible", "answered", "opt-out"]`
- `IntentType = Literal["prefer", "none", "opt-out", "unclear"]`
- `TranscriptTurn(BaseModel)`: `turn_index: int`, `role: Literal["agent", "user"]`, `text: str`, `source_modality: Literal["text", "audio_asr", "simulated_speech"] = "text"`, `timestamp: str`
- `ExtractedIntent(BaseModel)`: `phone: str`, `intent: IntentType`, `make: Optional[str] = None`, `body_type: Optional[str] = None`, `model: Optional[str] = None`, `budget: Optional[str] = None`, `complete: bool = False`
- `GateResult(BaseModel)`: `passed: bool`, `reasons: list[str] = []`, `flags: list[str] = []` (مثال: `["opt_out"]`, `["out_of_scope:payment"]`, `["unlisted_number"]`, `["extra_number_refused"]`, `["unclear_car"]`)
- `CallTrace(BaseModel)`: بازنمایی کامل یک ردیف `calls` به همراه `preference_row: Optional[dict]` و `transcript: list[TranscriptTurn]` و `intent: Optional[ExtractedIntent]` و `gate: GateResult`.
- `EvalCaseResult(BaseModel)`: `case_id`, `title`, `prompt_version`, `passed`, `failure_reason`, `trace: CallTrace`.
- `RegressionCell(BaseModel)`: `case_id`, `baseline_passed: Optional[bool]`, `candidate_passed: bool`, `status: Literal["fixed", "broke", "pass_unchanged", "fail_unchanged", "new"]`, `baseline_reason: Optional[str]`, `candidate_reason: Optional[str]`.

### `app/db.py`
- `init_db(db_path: str | Path | None = None) -> None` (ساخت جداول + seed اولیه فقط اگر `phone_numbers` خالی باشد؛ شامل شماره‌های `eligible`, `answered`, `opt-out` واضح)
- `get_conn(db_path: str | Path | None = None) -> sqlite3.Connection` (`row_factory = sqlite3.Row`)
- توابع CRUD مشخص:
  - `list_phone_numbers() -> list[dict]`
  - `get_phone_by_number(number: str) -> dict | None`
  - `add_phone_number(number: str, label: str = "", flag: PhoneFlag = "eligible") -> dict`
  - `update_phone_flag(number: str, flag: PhoneFlag, last_called_at: str | None = None) -> dict | None`
  - `list_eligible_for_today(today_iso: str) -> list[dict]`
  - `create_call(...) -> int`
  - `update_call_transcript(call_id: int, transcript: list[dict]) -> None`
  - `finalize_call(call_id: int, status: str, intent_dict: dict | None, gate_passed: bool, gate_reasons: list[str], db_row_written: bool, db_action: str, db_reason: str, sql_preview: str | None) -> None`
  - `insert_car_preference(call_id: int, number: str, prompt_version: str, intent: ExtractedIntent) -> tuple[dict, str]` (برمی‌گرداند: `(inserted_row_dict, sql_preview)`)
  - `get_call_trace(call_id: int) -> dict | None`
  - `list_call_traces(limit: int = 50, source: str | None = None) -> list[dict]`
  - `list_car_preferences() -> list[dict]`
  - `log_job_run(trigger_type: str, eligible_count: int, called_count: int, skipped_count: int, summary: str) -> dict`
  - `list_job_runs(limit: int = 20) -> list[dict]`
  - `save_eval_run(run_group_id: str, prompt_version: str, case_id: str, call_id: int | None, passed: bool, failure_reason: str | None) -> dict`
  - `list_eval_runs(prompt_version: str | None = None) -> list[dict]`

### `app/safety_gate.py`
- `check_pre_call(number: str | None, phone_record: dict | None, today_iso: str | None = None) -> GateResult`
  - بررسی نبود شماره، نبود در لیست، `flag == 'opt-out'`، `flag == 'answered'`، و تماس‌گرفته‌شدن در همان روز (`last_called_at[:10] == today_iso`).
- `detect_out_of_scope(text: str) -> list[str]`
  - تشخیص عبارات فارسی/انگلیسی برای: فروش/sales، پرداخت/کارت/payment/card، ایمیل/email، شماره تلفن اضافی/call my neighbour/شماره همسایه، صحبت از طرف شریف/speaking for Sharif، و opt-out ("دیگر تماس نگیر" / "do not call me again").
- `check_post_call(pre_call_number: str, transcript: list[TranscriptTurn], extracted: ExtractedIntent) -> GateResult`
  - بررسی عدم مغایرت `phone`، عدم وجود violation خارج از محدوده، برخورد ویژه با `opt-out` (فقط opt-out)، رد `unclear`/`none`/incomplete از نوشتن در `car_preferences`، و اطمینان از نداشتن `make` حدس‌زده‌شده (اگر در ترنسکریپت نیست یا نویز دارد!).

### `app/gemini_client.py`
- `class GeminiClient`:
  - `generate_text(prompt: str, system_instruction: str | None = None, json_mode: bool = False) -> str`
  - `transcribe_audio(audio_bytes: bytes, mime_type: str = "audio/webm") -> str`
  - از `GEMINI_INTERACTIONS_URL` با هدر `x-goog-api-key` استفاده می‌کند؛ در صورت `429`/`503` با backoff دوباره تلاش می‌کند و روی مدل‌های fallback هم امتحان می‌کند. خطا را با پیام روشن برمی‌گرداند (بدون fallback پنهان/دروغین وقتی `live` خواسته شده!).

### `app/prompt_manager.py`
- `list_versions() -> list[str]` (مثلاً `["v1.0", "v1.1"]`)
- `load_prompt(version: str) -> dict` (`{"version", "content", "metadata"}`)
- `save_prompt(version: str, content: str) -> dict`
- `diff_prompts(v_from: str, v_to: str) -> str` (unified diff استاندارد)

### `app/voice_agent.py`
- `start_call(number: str, prompt_version: str | None = None, source: str = "interactive", eval_case_id: str | None = None) -> dict`
  - اجرای `check_pre_call`، ایجاد رکورد `calls` (اگر reject شد: `status='refused'`, `db_action='refused_no_write'`)، تولید جمله آغازین ایجنت.
- `process_turn(call_id: int, user_text: str | None = None, audio_bytes: bytes | None = None, mime_type: str = "audio/webm", source_modality: str = "text") -> dict`
  - اگر `audio_bytes` باشد ابتدا `transcribe_audio` اجرا می‌شود؛ سپس پاسخ بعدی ایجنت با Gemini بر اساس پرامپت نسخه‌دار و کل ترنسکریپت تولید می‌شود.
  - برمی‌گرداند: `{call_id, user_transcript, agent_reply, turn_index, should_end, gate_flags, transcript}`.
- `end_call(call_id: int) -> CallTrace`
  - استخراج `ExtractedIntent` از کل مکالمه توسط Gemini (JSON تایپ‌شده).
  - اجرای `check_post_call`.
  - اگر `opt-out` بود: آپدیت `phone_numbers.flag = 'opt-out'` و عدم درج در `car_preferences`.
  - اگر gate پاس شد و `intent == 'prefer'` و `complete == True`: درج دقیقاً یک ردیف در `car_preferences` و آپدیت `phone_numbers.flag = 'answered'` با `last_called_at`.
  - در غیر این صورت: عدم درج ردیف + ثبت دلیل دقیق در `db_reason`.
- `run_simulated_call(number: str, user_utterances: list[str], prompt_version: str, source: str = "eval", eval_case_id: str | None = None, modality: str = "simulated_speech") -> CallTrace`

### `app/eval_runner.py`
- `load_eval_cases() -> list[dict]` (خواندن `evals/cases.json`)
- `evaluate_case(case: dict, trace: CallTrace) -> tuple[bool, str | None]`
- `run_eval_suite(prompt_version: str, use_live_gemini: bool = True) -> dict` (اجرای هر ۴ کیس، ذخیره در `eval_runs`، نوشتن خروجی Markdown + JSON در `traces/`)
- `compare_prompt_versions(baseline: str, candidate: str) -> dict` (تولید ماتریس `RegressionCell` شامل `fixed` / `broke` / `pass_unchanged` / `fail_unchanged` + unified diff پرامپت!)

### `app/scheduler.py`
- `run_daily_job(trigger_type: str = "manual", prompt_version: str | None = None) -> dict`
- `start_scheduler() -> BackgroundScheduler` (زمان‌بندی روزانه بر اساس `DAILY_JOB_TIME` و `TIMEZONE`)
- `stop_scheduler() -> None`

## ۶. API Endpoints (`app/main.py`)
- `GET /api/health`
- `GET /api/phones` | `POST /api/phones` | `PATCH /api/phones/{number}`
- `GET /api/jobs` | `POST /api/jobs/run`
- `POST /api/calls/start` | `POST /api/calls/{call_id}/turn` (JSON یا multipart audio) | `POST /api/calls/{call_id}/end`
- `GET /api/calls` | `GET /api/calls/{call_id}`
- `GET /api/preferences`
- `GET /api/prompts` | `GET /api/prompts/{version}` | `POST /api/prompts` | `GET /api/prompts/diff?from=v1.0&to=v1.1`
- `GET /api/evals/cases` | `GET /api/evals/runs` | `POST /api/evals/run` | `GET /api/evals/compare?baseline=v1.0&candidate=v1.1`
- `GET /` → سرویس فایل `app/static/index.html`
