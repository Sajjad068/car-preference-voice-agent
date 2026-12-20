"""FastAPI server entrypoint for HW3 Daily Car-Preference Voice Agent.

این فایل تمام endpointهای قرارداد ARCHITECTURE.md §6 را پیاده‌سازی می‌کند
و داشبورد وب تک‌صفحه‌ای (RTL فارسی) را از مسیر ``app/static/`` سرو می‌کند.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.config import get_settings
from app.db import (
    add_phone_number,
    get_call_trace,
    init_db,
    list_call_traces,
    list_car_preferences,
    list_eval_runs,
    list_job_runs,
    list_phone_numbers,
    update_phone_flag,
)
from app.eval_runner import compare_prompt_versions, load_eval_cases, run_eval_suite
from app.gemini_client import GeminiAPIError, GeminiClient
from app.prompt_manager import diff_prompts, list_versions, load_prompt, save_prompt
from app.scheduler import run_daily_job, start_scheduler, stop_scheduler
from app.schemas import PhoneFlag
from app.voice_agent import end_call, process_turn, start_call

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _scheduler_enabled() -> bool:
    """Control APScheduler via env so tests can disable background threads."""
    raw = os.getenv("ENABLE_SCHEDULER", "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _to_plain(obj: Any) -> Any:
    """Convert Pydantic models (or nested lists/dicts) into JSON-serializable objects."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, list):
        return [_to_plain(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    return obj


# --- Request Body Models ---


class AddPhoneRequest(BaseModel):
    number: str = Field(..., min_length=3, max_length=40)
    label: str = Field(default="", max_length=120)
    flag: PhoneFlag = "eligible"


class UpdatePhoneFlagRequest(BaseModel):
    flag: PhoneFlag
    last_called_at: Optional[str] = None


class RunJobRequest(BaseModel):
    prompt_version: Optional[str] = None
    trigger_type: Literal["manual", "scheduled"] = "manual"


class StartCallRequest(BaseModel):
    number: str = Field(..., min_length=1, max_length=40)
    prompt_version: Optional[str] = None
    source: Literal["interactive", "daily_job", "eval"] = "interactive"
    eval_case_id: Optional[str] = None


class SavePromptRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=40)
    content: str = Field(..., min_length=1)


class RunEvalRequest(BaseModel):
    prompt_version: str = Field(default="v1.2", min_length=1, max_length=40)
    use_live_gemini: bool = True


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)
    voice_name: Optional[str] = Field(default=None, max_length=60)


# --- Lifespan ---


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize SQLite schema/seed on startup and manage APScheduler cleanly."""
    init_db()
    scheduler_started = False
    if _scheduler_enabled():
        try:
            start_scheduler()
            scheduler_started = True
        except Exception as exc:  # pragma: no cover - defensive startup guard
            logger.warning("Failed to start scheduler: %s", exc)
    app.state.scheduler_started = scheduler_started
    try:
        yield
    finally:
        if scheduler_started:
            try:
                stop_scheduler()
            except Exception as exc:  # pragma: no cover - defensive shutdown guard
                logger.warning("Failed to stop scheduler: %s", exc)


app = FastAPI(
    title="HW3 — Daily Car-Preference Voice Agent",
    description="Outbound voice agent API, safety gate, explainable traces, and prompt regression dashboard.",
    version="1.0.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --- UI Entry ---


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="فایل داشبورد پیدا نشد.")
    return FileResponse(str(index_path))


# --- Health ---


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    """Return service health without exposing secrets or API key material."""
    settings = get_settings()
    db_ok = True
    phone_count = 0
    try:
        phone_count = len(list_phone_numbers())
    except Exception as exc:
        logger.error("Health check DB failure: %s", exc)
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "phone_count": phone_count,
        "active_prompt_version": settings.active_prompt_version,
        "gemini_configured": bool(settings.gemini_api_key and settings.gemini_api_key.strip()),
        "gemini_model": settings.gemini_model,
        "daily_job_time": settings.daily_job_time,
        "timezone": settings.timezone,
        "scheduler_enabled": _scheduler_enabled(),
        "scheduler_running": bool(getattr(app.state, "scheduler_started", False)),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --- Phone Numbers ---

_TTS_CACHE: OrderedDict[tuple[str, str], tuple[bytes, str]] = OrderedDict()
_TTS_CACHE_MAX = 32


@app.post("/api/tts")
async def api_tts(payload: TTSRequest) -> Response:
    """Synthesize spoken audio for interactive browser calls via Gemini TTS (never called by eval/daily_job)."""
    settings = get_settings()
    clean_text = payload.text.strip()
    effective_voice = (payload.voice_name or settings.gemini_tts_voice or "Kore").strip()
    cache_key = (clean_text, effective_voice)

    cached = _TTS_CACHE.get(cache_key)
    if cached is not None:
        _TTS_CACHE.move_to_end(cache_key)
        return Response(
            content=cached[0],
            media_type=cached[1],
            headers={"Cache-Control": "no-store", "X-TTS-Cache": "hit"},
        )

    try:
        audio_bytes, mime_type = await run_in_threadpool(
            GeminiClient().synthesize_speech,
            text=clean_text,
            voice_name=effective_voice,
        )
        _TTS_CACHE[cache_key] = (audio_bytes, mime_type)
        if len(_TTS_CACHE) > _TTS_CACHE_MAX:
            _TTS_CACHE.popitem(last=False)
        return Response(
            content=audio_bytes,
            media_type=mime_type,
            headers={"Cache-Control": "no-store", "X-TTS-Cache": "miss"},
        )
    except GeminiAPIError as exc:
        logger.warning("Gemini TTS failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        logger.exception("Unexpected TTS error")
        raise HTTPException(status_code=502, detail=f"خطا در تولید صوت: {exc}")


@app.get("/api/phones")
def api_list_phones() -> list[dict[str, Any]]:
    return list_phone_numbers()


@app.post("/api/phones", status_code=201)
def api_add_phone(payload: AddPhoneRequest) -> dict[str, Any]:
    cleaned_number = payload.number.strip()
    if not cleaned_number:
        raise HTTPException(status_code=400, detail="شماره تلفن نمی‌تواند خالی باشد.")
    try:
        return add_phone_number(
            number=cleaned_number,
            label=payload.label.strip(),
            flag=payload.flag,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=409,
            detail=f"شماره {cleaned_number} قبلاً در لیست شماره‌ها ثبت شده است.",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.patch("/api/phones/{number}")
def api_update_phone(number: str, payload: UpdatePhoneFlagRequest) -> dict[str, Any]:
    updated = update_phone_flag(
        number=number,
        flag=payload.flag,
        last_called_at=payload.last_called_at,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"شماره {number} پیدا نشد.")
    return updated


# --- Daily Jobs ---


@app.get("/api/jobs")
def api_list_jobs(limit: int = Query(default=20, ge=1, le=200)) -> list[dict[str, Any]]:
    return list_job_runs(limit=limit)


@app.post("/api/jobs/run")
async def api_run_job(payload: RunJobRequest | None = None) -> dict[str, Any]:
    req = payload or RunJobRequest()
    try:
        result = await run_in_threadpool(
            run_daily_job,
            trigger_type=req.trigger_type,
            prompt_version=req.prompt_version,
        )
        return _to_plain(result)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"نسخه پرامپت پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Daily job execution failed")
        raise HTTPException(status_code=502, detail=f"خطا در اجرای Daily Job: {exc}")


# --- Calls & Voice Conversation ---


@app.post("/api/calls/start")
async def api_start_call(payload: StartCallRequest) -> dict[str, Any]:
    try:
        result = await run_in_threadpool(
            start_call,
            number=payload.number.strip(),
            prompt_version=payload.prompt_version,
            source=payload.source,
            eval_case_id=payload.eval_case_id,
        )
        return _to_plain(result)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"نسخه پرامپت پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("start_call failed")
        raise HTTPException(status_code=502, detail=f"خطا در شروع تماس: {exc}")


@app.post("/api/calls/{call_id}/turn")
async def api_call_turn(call_id: int, request: Request) -> dict[str, Any]:
    """Handle either JSON ({transcript: ...}) or multipart/form-data (audio upload)."""
    content_type = (request.headers.get("content-type") or "").lower()
    user_text: Optional[str] = None
    audio_bytes: Optional[bytes] = None
    mime_type = "audio/webm"
    source_modality = "text"

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        uploaded = form.get("audio")
        raw_text = form.get("transcript") or form.get("text") or form.get("user_text")
        raw_modality = form.get("source_modality")

        if uploaded is not None and hasattr(uploaded, "read"):
            audio_bytes = await uploaded.read()
            if not audio_bytes:
                raise HTTPException(status_code=400, detail="فایل صوتی ارسال‌شده خالی است.")
            mime_type = getattr(uploaded, "content_type", None) or "audio/webm"
            source_modality = str(raw_modality) if raw_modality else "audio_asr"
        elif isinstance(raw_text, str) and raw_text.strip():
            user_text = raw_text.strip()
            source_modality = str(raw_modality) if raw_modality else "text"
        else:
            raise HTTPException(
                status_code=400,
                detail="باید فایل صوتی (audio) یا متن ترنسکریپت (transcript) ارسال شود.",
            )
    else:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="بدنه JSON نامعتبر است.")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="بدنه درخواست باید یک شیء JSON باشد.")
        raw_text = body.get("transcript") or body.get("text") or body.get("user_text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise HTTPException(status_code=400, detail="فیلد transcript نمی‌تواند خالی باشد.")
        user_text = raw_text.strip()
        source_modality = str(body.get("source_modality") or "text")

    try:
        result = await run_in_threadpool(
            process_turn,
            call_id=call_id,
            user_text=user_text,
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            source_modality=source_modality,
        )
        return _to_plain(result)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"تماس با شناسه {call_id} پیدا نشد.")
    except LookupError:
        raise HTTPException(status_code=404, detail=f"تماس با شناسه {call_id} پیدا نشد.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("process_turn failed for call_id=%s", call_id)
        raise HTTPException(status_code=502, detail=f"خطا در پردازش نوبت مکالمه: {exc}")


@app.post("/api/calls/{call_id}/end")
async def api_end_call(call_id: int) -> dict[str, Any]:
    try:
        trace = await run_in_threadpool(end_call, call_id=call_id)
        return _to_plain(trace)
    except (KeyError, LookupError):
        raise HTTPException(status_code=404, detail=f"تماس با شناسه {call_id} پیدا نشد.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("end_call failed for call_id=%s", call_id)
        raise HTTPException(status_code=502, detail=f"خطا در پایان تماس و استخراج Intent: {exc}")


@app.get("/api/calls")
def api_list_calls(
    limit: int = Query(default=50, ge=1, le=500),
    source: Optional[str] = Query(default=None),
) -> list[dict[str, Any]]:
    source_filter = source.strip() if source and source.strip() else None
    return list_call_traces(limit=limit, source=source_filter)


@app.get("/api/calls/{call_id}")
def api_get_call(call_id: int) -> dict[str, Any]:
    trace = get_call_trace(call_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Trace تماس با شناسه {call_id} پیدا نشد.")
    return _to_plain(trace)


# --- Car Preferences ---


@app.get("/api/preferences")
def api_list_preferences() -> list[dict[str, Any]]:
    return list_car_preferences()


# --- Prompts (NOTE: /diff MUST come before /{version}) ---


@app.get("/api/prompts")
def api_list_prompts() -> list[str]:
    return list_versions()


@app.get("/api/prompts/diff")
def api_diff_prompts(
    from_version: str = Query(..., alias="from"),
    to_version: str = Query(..., alias="to"),
) -> dict[str, Any]:
    try:
        diff_text = diff_prompts(from_version, to_version)
        return {
            "from": from_version,
            "to": to_version,
            "diff": diff_text,
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"نسخه پرامپت پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/prompts/{version}")
def api_get_prompt(version: str) -> dict[str, Any]:
    try:
        return load_prompt(version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"پرامپت نسخه {version} پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/prompts", status_code=201)
def api_save_prompt(payload: SavePromptRequest) -> dict[str, Any]:
    try:
        return save_prompt(payload.version.strip(), payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- Evals & Prompt Regression Comparison ---


@app.get("/api/evals/cases")
def api_eval_cases() -> list[dict[str, Any]]:
    try:
        return load_eval_cases()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"فایل کیس‌های Eval پیدا نشد: {exc}")


@app.get("/api/evals/runs")
def api_eval_runs(prompt_version: Optional[str] = Query(default=None)) -> list[dict[str, Any]]:
    version_filter = prompt_version.strip() if prompt_version and prompt_version.strip() else None
    return list_eval_runs(prompt_version=version_filter)


@app.post("/api/evals/run")
async def api_run_eval(payload: RunEvalRequest) -> dict[str, Any]:
    try:
        result = await run_in_threadpool(
            run_eval_suite,
            prompt_version=payload.prompt_version.strip(),
            use_live_gemini=payload.use_live_gemini,
        )
        return _to_plain(result)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"نسخه پرامپت یا فایل Eval پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("run_eval_suite failed")
        raise HTTPException(status_code=502, detail=f"خطا در اجرای Eval Suite: {exc}")


@app.get("/api/evals/compare")
def api_compare_evals(
    baseline: str = Query(default="v1.0"),
    candidate: str = Query(default="v1.2"),
) -> dict[str, Any]:
    try:
        result = compare_prompt_versions(baseline=baseline, candidate=candidate)
        return _to_plain(result)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"نسخه پرامپت پیدا نشد: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return structured JSON for unexpected errors without leaking secrets."""
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "خطای داخلی سرور رخ داد. جزئیات در لاگ سرور ثبت شد."},
    )
