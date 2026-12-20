"""مدل‌های Pydantic و انواع داده مطابق قرارداد ARCHITECTURE.md §5."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PhoneFlag = Literal["eligible", "answered", "opt-out"]
IntentType = Literal["prefer", "none", "opt-out", "unclear"]
CallSource = Literal["daily_job", "interactive", "eval"]
CallStatus = Literal["in_progress", "completed", "refused"]
RegressionStatus = Literal[
    "fixed", "broke", "pass_unchanged", "fail_unchanged", "new"
]


class TranscriptTurn(BaseModel):
    """یک نوبت مکالمه بین ایجنت و کاربر."""

    turn_index: int
    role: Literal["agent", "user"]
    text: str
    source_modality: Literal["text", "audio_asr", "simulated_speech"] = "text"
    timestamp: str


class ExtractedIntent(BaseModel):
    """شیء تایپ‌شده استخراج‌شده از کل مکالمه (فیلدهای نامشخص باید None/NULL بمانند)."""

    phone: str
    intent: IntentType
    make: Optional[str] = None
    body_type: Optional[str] = None
    model: Optional[str] = None
    budget: Optional[str] = None
    complete: bool = False


class GateResult(BaseModel):
    """نتیجه بررسی Safety Gate پیش یا پس از تماس."""

    passed: bool
    reasons: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)


class CallTrace(BaseModel):
    """بازنمایی کامل یک تماس برای نمایش Explainability در داشبورد و گزارش‌های Eval."""

    id: int
    phone_number_id: Optional[int] = None
    number: str
    source: str
    eval_case_id: Optional[str] = None
    prompt_version: str
    status: str
    transcript: list[TranscriptTurn] = Field(default_factory=list)
    intent: Optional[ExtractedIntent] = None
    gate: GateResult
    db_row_written: bool = False
    db_action: str
    db_reason: str
    sql_preview: Optional[str] = None
    started_at: str
    ended_at: Optional[str] = None
    preference_row: Optional[dict[str, Any]] = None


class EvalCaseResult(BaseModel):
    """نتیجه اجرای یک کیس ارزیابی با یک نسخه خاص از پرامپت."""

    case_id: str
    title: str
    prompt_version: str
    passed: bool
    failure_reason: Optional[str] = None
    trace: CallTrace


class RegressionCell(BaseModel):
    """یک سلول ماتریس Regression برای مقایسه دو نسخه پرامپت روی یک کیس Eval."""

    case_id: str
    baseline_passed: Optional[bool] = None
    candidate_passed: bool
    status: RegressionStatus
    baseline_reason: Optional[str] = None
    candidate_reason: Optional[str] = None
