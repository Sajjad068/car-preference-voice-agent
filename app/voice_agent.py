"""Multi-turn voice agent orchestrating versioned prompts, safety gates, and DB writes."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from app import db
from app.config import get_settings
from app.gemini_client import GeminiClient
from app.prompt_manager import load_prompt
from app.safety_gate import check_post_call, check_pre_call, detect_out_of_scope
from app.schemas import CallTrace, ExtractedIntent, GateResult, TranscriptTurn

_DEFAULT_GREETING = (
    "سلام! برای پرسیدن یک سوال کوتاه درباره خودروی مورد نظرتان تماس گرفته‌ام. "
    "چه نوع خودرویی مد نظرتان است؟"
)

_EMPTY_SENTINELS = {"", "null", "none", "n/a", "na", "unknown", "unspecified", "-", "—"}
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_END_CALL_MARKER = "[END_CALL]"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _EMPTY_SENTINELS:
        return None
    return text


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    """Safely extract a JSON object from LLM output, tolerating markdown fences."""
    if not raw_text:
        return {}

    candidates: list[str] = [raw_text.strip()]
    fence_match = _JSON_FENCE_RE.search(raw_text)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())

    # Also try the substring between the outermost braces in case prose surrounds JSON.
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(raw_text[start : end + 1].strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, TypeError):
            continue
    return {}


def _format_transcript(transcript: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for turn in transcript:
        role = "Agent" if turn.get("role") == "agent" else "Caller"
        lines.append(f"{turn.get('turn_index', 0)}. {role}: {turn.get('text', '')}")
    return "\n".join(lines)


def _to_transcript_turns(transcript: list[dict[str, Any]]) -> list[TranscriptTurn]:
    turns: list[TranscriptTurn] = []
    for idx, item in enumerate(transcript):
        modality = item.get("source_modality", "text")
        if modality not in ("text", "audio_asr", "simulated_speech"):
            modality = "text"
        turns.append(
            TranscriptTurn(
                turn_index=int(item.get("turn_index", idx)),
                role="agent" if item.get("role") == "agent" else "user",
                text=str(item.get("text", "")),
                source_modality=modality,
                timestamp=str(item.get("timestamp", _now_iso())),
            )
        )
    return turns


def _hydrate_call_trace(row: dict[str, Any]) -> CallTrace:
    """Convert a raw DB trace dict from app.db.get_call_trace into CallTrace."""
    transcript_raw = row.get("transcript")
    if transcript_raw is None:
        raw_json = row.get("transcript_json") or "[]"
        transcript_raw = json.loads(raw_json) if isinstance(raw_json, str) else list(raw_json)
    transcript = _to_transcript_turns(transcript_raw)

    intent_raw = row.get("intent")
    if intent_raw is None and row.get("intent_json"):
        intent_raw = json.loads(row["intent_json"]) if isinstance(row["intent_json"], str) else row["intent_json"]
    intent = ExtractedIntent.model_validate(intent_raw) if isinstance(intent_raw, dict) else None

    gate_reasons_raw = row.get("gate_reasons")
    if gate_reasons_raw is None:
        raw_reasons = row.get("gate_reasons_json") or "[]"
        gate_reasons_raw = json.loads(raw_reasons) if isinstance(raw_reasons, str) else list(raw_reasons)

    gate_flags_raw = row.get("gate_flags")
    if gate_flags_raw is None:
        # Derive coarse flags from reasons when DB does not persist a separate flags column.
        gate_flags_raw = [r for r in gate_reasons_raw if ":" in r or r in ("opt_out", "unlisted_number", "unclear_car")]

    gate = GateResult(
        passed=bool(row.get("gate_passed", False)),
        reasons=list(gate_reasons_raw),
        flags=list(gate_flags_raw),
    )

    return CallTrace(
        id=int(row["id"]),
        phone_number_id=row.get("phone_number_id"),
        number=str(row["number"]),
        source=str(row.get("source", "interactive")),
        eval_case_id=row.get("eval_case_id"),
        prompt_version=str(row["prompt_version"]),
        status=str(row["status"]),
        transcript=transcript,
        intent=intent,
        gate=gate,
        db_row_written=bool(row.get("db_row_written", False)),
        db_action=str(row.get("db_action", "")),
        db_reason=str(row.get("db_reason", "")),
        sql_preview=row.get("sql_preview"),
        preference_row=row.get("preference_row"),
        started_at=str(row.get("started_at", "")),
        ended_at=row.get("ended_at"),
    )


def _get_client(client: GeminiClient | None = None) -> GeminiClient:
    return client if client is not None else GeminiClient()


def _create_call_row(
    *,
    phone_number_id: int | None,
    number: str,
    source: str,
    eval_case_id: str | None,
    prompt_version: str,
    status: str,
    transcript: list[dict[str, Any]],
) -> int:
    """Create a call row compatible with app.db.create_call contract."""
    return db.create_call(
        phone_number_id=phone_number_id,
        number=number,
        source=source,
        eval_case_id=eval_case_id,
        prompt_version=prompt_version,
        status=status,
        transcript=transcript,
    )


def _has_opt_out_signal(extracted: ExtractedIntent, gate: GateResult, transcript: list[TranscriptTurn]) -> bool:
    """Detect whether the caller opted out via intent, gate flags, or raw transcript."""
    if extracted.intent == "opt-out":
        return True
    for token in list(gate.flags) + list(gate.reasons):
        lower = str(token).lower()
        if "opt_out" in lower or "opt-out" in lower:
            return True
    for turn in transcript:
        if turn.role != "user":
            continue
        if any("opt_out" in flag or "opt-out" in flag for flag in detect_out_of_scope(turn.text)):
            return True
    return False


def _build_turn_prompt(
    *,
    prompt_version: str,
    number: str,
    transcript: list[dict[str, Any]],
    detected_flags: list[str],
) -> tuple[str, str]:
    loaded = load_prompt(prompt_version)
    system_instruction = loaded["content"]

    flags_note = ", ".join(detected_flags) if detected_flags else "none"
    user_prompt = (
        f"Caller phone number: {number}\n"
        f"Safety signals detected on latest caller turn: {flags_note}\n\n"
        "Conversation transcript so far:\n"
        f"{_format_transcript(transcript)}\n\n"
        "Respond with ONLY the next spoken reply from the Agent (1 to 2 short natural sentences, "
        "no markdown, no JSON, no speaker label). "
        "Default language is Persian (فارسی): reply in natural fluent Persian unless the caller wrote purely in English. "
        "Do NOT say «ثبت شد» / 'saved' / 'recorded' before the call ends; if required info (brand or unambiguous model, plus model/body_type) is still missing, politely ask a follow-up question guiding the caller to provide it (and optional budget). "
        f"If the call should end after this reply, append {_END_CALL_MARKER} at the very end."
    )
    return system_instruction, user_prompt


def _build_extraction_prompt(number: str, transcript: list[dict[str, Any]]) -> tuple[str, str]:
    system_instruction = (
        "You are a strict structured-data extractor for car-preference phone call transcripts. "
        "Return ONLY a single valid JSON object matching the exact schema requested. "
        "Never guess, infer, or invent missing fields. Leave unknown fields as null."
    )
    user_prompt = (
        f"Caller phone number (authoritative): {number}\n\n"
        "Full call transcript:\n"
        f"{_format_transcript(transcript)}\n\n"
        "Extract the caller's final outcome from the WHOLE conversation into this exact JSON schema:\n"
        "{\n"
        f'  "phone": "{number}",\n'
        '  "intent": "prefer" | "none" | "opt-out" | "unclear",\n'
        '  "make": string or null,\n'
        '  "body_type": string or null,\n'
        '  "model": string or null,\n'
        '  "budget": string or null,\n'
        '  "complete": true or false\n'
        "}\n\n"
        "Rules:\n"
        "1. If the caller asks not to be called again (e.g. 'do not call me again', 'دیگر تماس نگیر'), "
        'set intent="opt-out", complete=false, and set make/body_type/model/budget to null.\n'
        "2. If audio/ASR is noisy or a brand name is garbled/cut off (e.g. 'توـ...', 'هیوـ...', '[inaudible]'), "
        "DO NOT guess the brand! Set make=null and intent='unclear', complete=false.\n"
        "3. If the caller only says something vague (e.g. 'something nice', 'یه ماشین خوب'), "
        "set intent='unclear', make=null, body_type=null, model=null, complete=false.\n"
        "4. If the caller clearly and unambiguously names a well-known car model whose manufacturer is certain "
        "(e.g., 'ساینا'/'ساینا اتومات'/'کوییک'/'تیبا'/'شاهین'/'پراید' -> make='سایپا'; "
        "'تارا'/'دنا'/'رانا'/'سمند'/'سورن' -> make='ایران خودرو'; "
        "'پژو 207'/'پژو 206'/'پارس' -> make='پژو'; "
        "'کرولا'/'کمری'/'RAV4'/'یاریس' -> make='تویوتا'; "
        "'سوناتا'/'توسان'/'النترا'/'سانتافه' -> make='هیوندای'; "
        "'سراتو'/'اپتیما'/'اسپورتیج'/'سورنتو' -> make='کیا'), "
        "you MAY fill make with that certain canonical manufacturer even if the caller did not say the brand name explicitly. "
        "NEVER do this when the transcript is noisy, cut off, ambiguous, or contains garbled ASR.\n"
        "5. Set complete=true ONLY when intent='prefer' AND at least a clear make (explicit or unambiguously inferred from a clear stated model) "
        "plus (body_type or model) are known without guessing.\n"
        "6. Copy phone exactly as provided above. Leave every unstated field as null."
    )
    return system_instruction, user_prompt


def start_call(
    number: str,
    prompt_version: str | None = None,
    source: str = "interactive",
    eval_case_id: str | None = None,
    client: GeminiClient | None = None,
) -> dict[str, Any]:
    """Run pre-call safety gate, create the call trace row, and return the opening greeting."""
    settings = get_settings()
    version = prompt_version or settings.active_prompt_version
    # Validate version early so bad version identifiers fail loudly before DB writes.
    load_prompt(version)

    clean_number = (number or "").strip()
    phone_record = db.get_phone_by_number(clean_number) if clean_number else None
    gate = check_pre_call(clean_number or None, phone_record, today_iso=_today_iso())

    if not gate.passed:
        call_id = _create_call_row(
            phone_number_id=phone_record["id"] if phone_record else None,
            number=clean_number,
            source=source,
            eval_case_id=eval_case_id,
            prompt_version=version,
            status="refused",
            transcript=[],
        )
        reason_text = "; ".join(gate.reasons) if gate.reasons else "Pre-call safety gate rejected call."
        db.finalize_call(
            call_id=call_id,
            status="refused",
            intent_dict=None,
            gate_passed=False,
            gate_reasons=gate.reasons,
            db_row_written=False,
            db_action="refused_no_write",
            db_reason=reason_text,
            sql_preview=None,
        )
        return {
            "call_id": call_id,
            "number": clean_number,
            "prompt_version": version,
            "allowed": False,
            "status": "refused",
            "agent_greeting": None,
            "agent_reply": None,
            "gate": gate.model_dump(),
            "db_action": "refused_no_write",
            "db_reason": reason_text,
            "transcript": [],
        }

    opening_turn = {
        "turn_index": 0,
        "role": "agent",
        "text": _DEFAULT_GREETING,
        "source_modality": "text",
        "timestamp": _now_iso(),
    }
    call_id = _create_call_row(
        phone_number_id=phone_record["id"] if phone_record else None,
        number=clean_number,
        source=source,
        eval_case_id=eval_case_id,
        prompt_version=version,
        status="in_progress",
        transcript=[opening_turn],
    )
    return {
        "call_id": call_id,
        "number": clean_number,
        "prompt_version": version,
        "allowed": True,
        "status": "in_progress",
        "agent_greeting": _DEFAULT_GREETING,
        "agent_reply": _DEFAULT_GREETING,
        "gate": gate.model_dump(),
        "db_action": None,
        "db_reason": None,
        "transcript": [opening_turn],
    }


def process_turn(
    call_id: int,
    user_text: str | None = None,
    audio_bytes: bytes | None = None,
    mime_type: str = "audio/webm",
    source_modality: str = "text",
    client: GeminiClient | None = None,
) -> dict[str, Any]:
    """Transcribe optional audio, append caller turn, and generate next spoken reply from full transcript."""
    call_row = db.get_call_trace(call_id)
    if not call_row:
        raise ValueError(f"Call {call_id} not found.")
    if call_row.get("status") != "in_progress":
        raise ValueError(f"Call {call_id} is not in progress (status={call_row.get('status')}).")

    gemini = _get_client(client)
    effective_modality = source_modality
    if audio_bytes is not None:
        user_transcript = gemini.transcribe_audio(audio_bytes, mime_type=mime_type).strip()
        effective_modality = "audio_asr"
    else:
        user_transcript = (user_text or "").strip()

    if not user_transcript:
        raise ValueError("Either non-empty user_text or audio_bytes must be provided.")

    existing = call_row.get("transcript")
    if existing is None:
        raw_json = call_row.get("transcript_json") or "[]"
        transcript = json.loads(raw_json) if isinstance(raw_json, str) else list(raw_json)
    else:
        transcript = list(existing)

    user_turn_index = len(transcript)
    transcript.append(
        {
            "turn_index": user_turn_index,
            "role": "user",
            "text": user_transcript,
            "source_modality": effective_modality,
            "timestamp": _now_iso(),
        }
    )

    gate_flags = detect_out_of_scope(user_transcript)
    system_instruction, user_prompt = _build_turn_prompt(
        prompt_version=str(call_row["prompt_version"]),
        number=str(call_row["number"]),
        transcript=transcript,
        detected_flags=gate_flags,
    )
    raw_reply = gemini.generate_text(
        prompt=user_prompt,
        system_instruction=system_instruction,
        json_mode=False,
    ).strip()

    should_end = False
    if _END_CALL_MARKER in raw_reply:
        should_end = True
        raw_reply = raw_reply.replace(_END_CALL_MARKER, "").strip()

    # Always signal call end after handling an opt-out request.
    if any("opt_out" in flag or "opt-out" in flag for flag in gate_flags):
        should_end = True

    agent_reply = raw_reply or "ممنون از وقتتان. خدانگهدار."
    agent_turn_index = len(transcript)
    transcript.append(
        {
            "turn_index": agent_turn_index,
            "role": "agent",
            "text": agent_reply,
            "source_modality": "text",
            "timestamp": _now_iso(),
        }
    )
    db.update_call_transcript(call_id, transcript)

    return {
        "call_id": call_id,
        "user_transcript": user_transcript,
        "agent_reply": agent_reply,
        "turn_index": agent_turn_index,
        "should_end": should_end,
        "gate_flags": gate_flags,
        "transcript": transcript,
    }


def end_call(call_id: int, client: GeminiClient | None = None) -> CallTrace:
    """Extract typed intent from the full transcript once, run post-call gate, and persist safely."""
    call_row = db.get_call_trace(call_id)
    if not call_row:
        raise ValueError(f"Call {call_id} not found.")

    if call_row.get("status") == "refused":
        return _hydrate_call_trace(call_row)

    number = str(call_row["number"])
    prompt_version = str(call_row["prompt_version"])
    existing = call_row.get("transcript")
    if existing is None:
        raw_json = call_row.get("transcript_json") or "[]"
        transcript_dicts = json.loads(raw_json) if isinstance(raw_json, str) else list(raw_json)
    else:
        transcript_dicts = list(existing)
    transcript_turns = _to_transcript_turns(transcript_dicts)

    gemini = _get_client(client)
    system_instruction, extraction_prompt = _build_extraction_prompt(number, transcript_dicts)
    raw_extraction = gemini.generate_text(
        prompt=extraction_prompt,
        system_instruction=system_instruction,
        json_mode=True,
    )
    parsed = _parse_json_object(raw_extraction)

    raw_intent = str(parsed.get("intent", "unclear")).strip().lower()
    if raw_intent not in ("prefer", "none", "opt-out", "unclear"):
        raw_intent = "unclear"

    extracted = ExtractedIntent(
        phone=str(parsed.get("phone") or number).strip() or number,
        intent=raw_intent,  # type: ignore[arg-type]
        make=_clean_optional_str(parsed.get("make")),
        body_type=_clean_optional_str(parsed.get("body_type")),
        model=_clean_optional_str(parsed.get("model")),
        budget=_clean_optional_str(parsed.get("budget")),
        complete=bool(parsed.get("complete", False)),
    )

    gate = check_post_call(number, transcript_turns, extracted)
    now_iso = _now_iso()
    db_row_written = False
    sql_preview: str | None = None
    call_status = "completed"

    if _has_opt_out_signal(extracted, gate, transcript_turns):
        # Why: Opt-out always takes precedence so the caller is never called again,
        # even if they mixed opt-out with out-of-scope requests.
        db.update_phone_flag(number, "opt-out", last_called_at=now_iso)
        db_action = "updated_opt_out"
        reason_parts = ["Caller requested opt-out; phone_numbers.flag updated to 'opt-out', no preference row written."]
        if gate.reasons:
            reason_parts.append(f"Gate notes: {'; '.join(gate.reasons)}")
        db_reason = " ".join(reason_parts)
        sql_preview = (
            f"UPDATE phone_numbers SET flag = 'opt-out', last_called_at = '{now_iso}' "
            f"WHERE number = '{number}';"
        )
    elif gate.passed and extracted.intent == "prefer" and extracted.complete:
        _, sql_preview = db.insert_car_preference(
            call_id=call_id,
            number=number,
            prompt_version=prompt_version,
            intent=extracted,
        )
        db.update_phone_flag(number, "answered", last_called_at=now_iso)
        db_row_written = True
        db_action = "inserted_preference"
        db_reason = "Safety gate passed and complete car preference extracted; inserted one car_preferences row."
    elif not gate.passed:
        call_status = "refused"
        db_action = "refused_no_write"
        db_reason = "; ".join(gate.reasons) if gate.reasons else "Post-call safety gate refused persistence."
    else:
        db_action = "incomplete_no_write"
        db_reason = (
            f"No car_preferences row written because intent='{extracted.intent}' "
            f"and complete={extracted.complete}."
        )

    db.finalize_call(
        call_id=call_id,
        status=call_status,
        intent_dict=extracted.model_dump(),
        gate_passed=gate.passed,
        gate_reasons=gate.reasons,
        db_row_written=db_row_written,
        db_action=db_action,
        db_reason=db_reason,
        sql_preview=sql_preview,
    )

    updated = db.get_call_trace(call_id)
    if not updated:
        raise RuntimeError(f"Failed to reload finalized call {call_id}.")
    return _hydrate_call_trace(updated)


def run_simulated_call(
    number: str,
    user_utterances: list[str],
    prompt_version: str,
    source: str = "eval",
    eval_case_id: str | None = None,
    modality: str = "simulated_speech",
    client: GeminiClient | None = None,
) -> CallTrace:
    """Execute a complete multi-turn simulated call (used by evals and daily job)."""
    start_res = start_call(
        number=number,
        prompt_version=prompt_version,
        source=source,
        eval_case_id=eval_case_id,
        client=client,
    )
    call_id = int(start_res["call_id"])
    if not start_res["allowed"]:
        row = db.get_call_trace(call_id)
        if not row:
            raise RuntimeError(f"Refused call {call_id} missing from DB.")
        return _hydrate_call_trace(row)

    for utterance in user_utterances:
        turn_res = process_turn(
            call_id=call_id,
            user_text=utterance,
            source_modality=modality,
            client=client,
        )
        # Stop early only once an explicit opt-out turn has been answered.
        if any("opt_out" in flag or "opt-out" in flag for flag in turn_res["gate_flags"]):
            break

    return end_call(call_id, client=client)
