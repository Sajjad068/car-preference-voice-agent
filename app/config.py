"""تنظیمات مرکزی برنامه HW3 (خواندن امن از متغیرهای محیطی و فایل .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# مسیر ریشه پروژه HW3 (والد پوشه app)
BASE_DIR = Path(__file__).resolve().parent.parent

_ENV_LOADED = False


def _ensure_env_loaded() -> None:
    """فایل HW3/.env را فقط یک‌بار و بدون overwrite کردن env تست‌ها بارگذاری می‌کند."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    env_path = BASE_DIR / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)
    _ENV_LOADED = True


def _parse_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _resolve_path(raw: str, default_rel: str) -> Path:
    value = raw.strip() if raw and raw.strip() else default_rel
    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def _parse_bool(raw: str | None, default: bool = True) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """تنظیمات زمان اجرای سرور، Gemini، زمان‌بندی روزانه و مسیرهای داده."""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_fallback_models: list[str] = field(
        default_factory=lambda: ["gemini-3-flash-preview"]
    )
    gemini_interactions_url: str = (
        "https://generativelanguage.googleapis.com/v1beta/interactions"
    )
    gemini_tts_model: str = "gemini-3.8-flash-lite-tts"
    gemini_tts_fallback_models: list[str] = field(
        default_factory=lambda: [
            "gemini-3.8-flash-tts",
            "gemini-3.1-flash-tts-preview",
            "gemini-2.5-flash-preview-tts",
        ]
    )
    gemini_tts_voice: str = "Kore"
    gemini_tts_base_url: str = (
        "https://generativelanguage.googleapis.com/v1beta/models"
    )
    daily_job_time: str = "09:00"
    timezone: str = "Asia/Tehran"
    db_path: Path = BASE_DIR / "data" / "hw3.db"
    host: str = "0.0.0.0"
    port: int = 8000
    active_prompt_version: str = "v1.2"
    prompts_dir: Path = BASE_DIR / "prompts"
    traces_dir: Path = BASE_DIR / "traces"
    evals_dir: Path = BASE_DIR / "evals"
    gemini_timeout_seconds: float = 15.0
    enable_scheduler: bool = True


def get_settings() -> Settings:
    """تنظیمات را هر بار از os.environ می‌سازد تا monkeypatch در تست‌ها بدون کش کار کند."""
    _ensure_env_loaded()

    raw_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3-flash-preview")
    raw_tts_fallbacks = os.getenv(
        "GEMINI_TTS_FALLBACK_MODELS",
        "gemini-3.8-flash-tts,gemini-3.1-flash-tts-preview,gemini-2.5-flash-preview-tts",
    )
    raw_port = os.getenv("PORT", "8000")
    raw_timeout = os.getenv("GEMINI_TIMEOUT_SECONDS", "15")

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()
        or "gemini-4-hydrogen",
        gemini_fallback_models=_parse_csv(raw_fallbacks),
        gemini_interactions_url=os.getenv(
            "GEMINI_INTERACTIONS_URL",
            "https://generativelanguage.googleapis.com/v1beta/interactions",
        ).strip(),
        gemini_tts_model=os.getenv(
            "GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts"
        ).strip()
        or "gemini-3.8-flash-lite-tts",
        gemini_tts_fallback_models=_parse_csv(raw_tts_fallbacks),
        gemini_tts_voice=os.getenv("GEMINI_TTS_VOICE", "Kore").strip() or "Kore",
        gemini_tts_base_url=os.getenv(
            "GEMINI_TTS_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta/models",
        ).strip().rstrip("/"),
        daily_job_time=os.getenv("DAILY_JOB_TIME", "09:00").strip() or "09:00",
        timezone=os.getenv("TIMEZONE", "Asia/Tehran").strip() or "Asia/Tehran",
        db_path=_resolve_path(os.getenv("DB_PATH", ""), "data/hw3.db"),
        host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=int(raw_port) if raw_port.strip().isdigit() else 8000,
        active_prompt_version=os.getenv("ACTIVE_PROMPT_VERSION", "v1.2").strip()
        or "v1.2",
        prompts_dir=_resolve_path(os.getenv("PROMPTS_DIR", ""), "prompts"),
        traces_dir=_resolve_path(os.getenv("TRACES_DIR", ""), "traces"),
        evals_dir=_resolve_path(os.getenv("EVALS_DIR", ""), "evals"),
        gemini_timeout_seconds=float(raw_timeout) if raw_timeout.strip() else 15.0,
        enable_scheduler=_parse_bool(os.getenv("ENABLE_SCHEDULER"), default=True),
    )
