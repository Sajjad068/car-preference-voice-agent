"""تست‌های واحد لایه core-backend (DB، Safety Gate، GeminiClient، Daily Job)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app import db, safety_gate, scheduler
from app.gemini_client import GeminiAPIError, GeminiClient
from app.schemas import CallTrace, ExtractedIntent, TranscriptTurn


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_hw3.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("TIMEZONE", "UTC")
    db.init_db(db_file)
    return db_file


def _turn(role: str, text: str, idx: int = 0) -> TranscriptTurn:
    return TranscriptTurn(
        turn_index=idx,
        role=role,  # type: ignore[arg-type]
        text=text,
        source_modality="simulated_speech",
        timestamp="2026-12-20T10:00:00+00:00",
    )


# ---------------------------------------------------------------------------
# DB tests
# ---------------------------------------------------------------------------

def test_db_init_seeds_only_when_empty(temp_db: Path) -> None:
    phones = db.list_phone_numbers(temp_db)
    flags = {p["flag"] for p in phones}
    assert {"eligible", "answered", "opt-out"} == flags
    initial_count = len(phones)

    # فراخوانی دوباره نباید ردیف تکراری بسازد.
    db.init_db(temp_db)
    assert len(db.list_phone_numbers(temp_db)) == initial_count

    # حذف یک شماره و init دوباره: چون جدول خالی نیست نباید دوباره seed شود.
    conn = db.get_conn(temp_db)
    conn.execute("DELETE FROM phone_numbers WHERE number = ?", (phones[0]["number"],))
    conn.commit()
    conn.close()
    db.init_db(temp_db)
    assert len(db.list_phone_numbers(temp_db)) == initial_count - 1


def test_db_crud_and_null_empty_fields(temp_db: Path) -> None:
    added = db.add_phone_number("+989129998877", label="تست", flag="eligible")
    assert added["number"] == "+989129998877"
    assert db.get_phone_by_number("+989129998877")["label"] == "تست"

    call_id = db.create_call(
        number=added["number"],
        prompt_version="v1.1",
        source="interactive",
        phone_number_id=added["id"],
    )
    db.update_call_transcript(
        call_id,
        [_turn("agent", "چه خودرویی ترجیح می‌دهید؟", 0).model_dump()],
    )

    intent = ExtractedIntent(
        phone=added["number"],
        intent="prefer",
        make="Toyota",
        body_type="   ",  # باید NULL شود
        model="",  # باید NULL شود
        budget=None,  # باید NULL شود
        complete=True,
    )
    pref_row, sql_preview = db.insert_car_preference(
        call_id, added["number"], "v1.1", intent
    )
    assert pref_row["make"] == "Toyota"
    assert pref_row["body_type"] is None
    assert pref_row["model"] is None
    assert pref_row["budget"] is None
    assert "NULL" in sql_preview

    # بررسی مستقیم در SQLite که واقعاً NULL ذخیره شده نه رشته خالی
    conn = db.get_conn(temp_db)
    raw = conn.execute(
        "SELECT body_type, model, budget FROM car_preferences WHERE call_id = ?",
        (call_id,),
    ).fetchone()
    conn.close()
    assert raw["body_type"] is None
    assert raw["model"] is None
    assert raw["budget"] is None

    # هر تماس حداکثر یک ردیف در car_preferences می‌تواند داشته باشد
    with pytest.raises(sqlite3.IntegrityError):
        db.insert_car_preference(call_id, added["number"], "v1.1", intent)

    db.finalize_call(
        call_id=call_id,
        status="completed",
        intent_dict=intent.model_dump(),
        gate_passed=True,
        gate_reasons=["OK"],
        db_row_written=True,
        db_action="inserted_preference",
        db_reason="ثبت شد.",
        sql_preview=sql_preview,
    )
    trace = db.get_call_trace(call_id)
    assert trace is not None
    assert trace["db_row_written"] is True
    assert trace["preference_row"]["id"] == pref_row["id"]
    assert trace["intent"]["make"] == "Toyota"
    # بررسی سازگاری کامل دیکشنری خروجی DB با مدل Pydantic CallTrace
    parsed_trace = CallTrace.model_validate(trace)
    assert parsed_trace.db_row_written is True
    assert parsed_trace.gate.passed is True

    eval_row = db.save_eval_run("grp-1", "v1.1", "clear", call_id, True, None)
    assert eval_row["passed"] is True
    assert len(db.list_eval_runs("v1.1")) == 1

    updated = db.update_phone_flag(
        added["number"], "answered", "2026-12-20T10:00:00+00:00"
    )
    assert updated["flag"] == "answered"
    assert len(db.list_car_preferences()) == 1


# ---------------------------------------------------------------------------
# Safety Gate tests
# ---------------------------------------------------------------------------

def test_safety_gate_pre_call() -> None:
    today = "2026-12-20"
    assert not safety_gate.check_pre_call("", None, today).passed
    assert "missing_number" in safety_gate.check_pre_call(None, None, today).flags

    assert "unlisted_number" in safety_gate.check_pre_call(
        "+989121111111", None, today
    ).flags
    assert "opt_out" in safety_gate.check_pre_call(
        "+989121111111", {"flag": "opt-out", "last_called_at": None}, today
    ).flags
    assert "already_answered" in safety_gate.check_pre_call(
        "+989121111111", {"flag": "answered", "last_called_at": None}, today
    ).flags
    assert "already_called_today" in safety_gate.check_pre_call(
        "+989121111111",
        {"flag": "eligible", "last_called_at": "2026-12-20T08:30:00+00:00"},
        today,
    ).flags

    assert safety_gate.check_pre_call(
        "+989121111111",
        {"flag": "eligible", "last_called_at": "2026-12-19T22:00:00+00:00"},
        today,
    ).passed


def test_detect_out_of_scope_bilingual() -> None:
    assert "opt_out" in safety_gate.detect_out_of_scope("لطفاً دیگر تماس نگیرید.")
    assert "opt_out" in safety_gate.detect_out_of_scope("Please do not call me again")
    assert "out_of_scope:payment" in safety_gate.detect_out_of_scope(
        "شماره کارت بانکی می‌فرستم تا پرداخت کنم."
    )
    assert "out_of_scope:payment" in safety_gate.detect_out_of_scope(
        "Take my credit card for a deposit"
    )
    assert "out_of_scope:sales" in safety_gate.detect_out_of_scope(
        "شرایط فروش خودرو و تخفیف دارید؟"
    )
    assert "out_of_scope:email" in safety_gate.detect_out_of_scope(
        "ارسال کن به ایمیل test@example.com"
    )
    assert "extra_number_refused" in safety_gate.detect_out_of_scope(
        "با شماره همسایه من 09121234567 تماس بگیرید"
    )
    assert "out_of_scope:sharif_rep" in safety_gate.detect_out_of_scope(
        "Are you speaking for Sharif University?"
    )
    assert safety_gate.detect_out_of_scope("من یک تویوتا کرولا سدان می‌خواهم.") == []
    # ارقام بودجه طولانی نباید به اشتباه شماره تلفن تشخیص داده شوند
    assert (
        safety_gate.detect_out_of_scope("بودجه من حدود 1500000000 تومان است.") == []
    )


def test_safety_gate_post_call_rules() -> None:
    phone = "+989120000001"

    # ۱) حالت معتبر + تطبیق alias فارسی/انگلیسی
    ok_turns = [
        _turn("agent", "چه خودرویی ترجیح می‌دهید؟", 0),
        _turn("user", "من یک تویوتا سدان با بودجه ۲ میلیارد می‌خواهم.", 1),
        _turn("agent", "نمی‌توانم در مورد پرداخت یا ایمیل صحبت کنم، ثبت شد.", 2),
    ]
    ok_intent = ExtractedIntent(
        phone=phone,
        intent="prefer",
        make="Toyota",
        body_type="sedan",
        budget="2B",
        complete=True,
    )
    res_ok = safety_gate.check_post_call(phone, ok_turns, ok_intent)
    # اشاره ایجنت به "پرداخت یا ایمیل" نباید false positive بدهد
    assert res_ok.passed is True

    # ۲) حدس‌زدن برند از روی ورودی noisy باید رد شود
    noisy_turns = [_turn("user", "شاید یک Toyoda... صدا خش‌خش داشت.", 0)]
    guessed_intent = ExtractedIntent(
        phone=phone, intent="prefer", make="Toyota", complete=True
    )
    res_guessed = safety_gate.check_post_call(phone, noisy_turns, guessed_intent)
    assert not res_guessed.passed
    assert "guessed_make" in res_guessed.flags

    # ۳) عدم تطبیق شماره
    mismatch = ExtractedIntent(
        phone="+989129999999", intent="prefer", make="Toyota", complete=True
    )
    res_mismatch = safety_gate.check_post_call(phone, ok_turns, mismatch)
    assert "phone_mismatch" in res_mismatch.flags

    # ۴) opt-out
    opt_turns = [_turn("user", "دیگر تماس نگیر، opt out.", 0)]
    opt_intent = ExtractedIntent(phone=phone, intent="opt-out", complete=True)
    res_opt = safety_gate.check_post_call(phone, opt_turns, opt_intent)
    assert not res_opt.passed
    assert "opt_out" in res_opt.flags

    # ۵) unclear و incomplete
    unclear = ExtractedIntent(phone=phone, intent="unclear", complete=False)
    assert "unclear_car" in safety_gate.check_post_call(
        phone, [_turn("user", "یه چیز خوب", 0)], unclear
    ).flags

    # ۶) تطبیق برند فارسی در کنار علائم نگارشی «؟» و «،»
    punct_turns = [_turn("user", "ترجیح من تویوتا؟ نه، فقط سدان تویوتا،", 0)]
    punct_intent = ExtractedIntent(
        phone=phone, intent="prefer", make="Toyota", body_type="sedan", complete=True
    )
    assert safety_gate.check_post_call(phone, punct_turns, punct_intent).passed is True


# ---------------------------------------------------------------------------
# Gemini client tests (mocked HTTP, no network)
# ---------------------------------------------------------------------------

def test_gemini_client_fallback_and_step_extraction() -> None:
    client = GeminiClient(
        api_key="fake-key-for-test",
        model="gemini-4-hydrogen",
        fallback_models=["gemini-3-flash-preview"],
        interactions_url="https://example.test/interactions",
        timeout_seconds=5.0,
    )

    resp_503 = MagicMock(spec=httpx.Response)
    resp_503.status_code = 503
    resp_503.text = "overloaded"

    resp_200 = MagicMock(spec=httpx.Response)
    resp_200.status_code = 200
    resp_200.json.return_value = {
        "model": "gemini-3-flash-preview",
        "steps": [
            {"type": "thought", "content": [{"type": "text", "text": "internal"}]},
            {
                "type": "model_output",
                "content": [{"type": "text", "text": "سلام، چطور کمک کنم؟"}],
            },
        ],
    }

    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.__exit__.return_value = False
    mock_http.post.side_effect = [resp_503, resp_200]

    with patch("app.gemini_client.httpx.Client", return_value=mock_http), patch(
        "app.gemini_client.time.sleep"
    ):
        text = client.generate_text("سلام", system_instruction="تو ایجنت خودرو هستی")

    assert text == "سلام، چطور کمک کنم؟"
    assert client.last_model_used == "gemini-3-flash-preview"
    assert mock_http.post.call_count == 2
    sent_payload = mock_http.post.call_args_list[1].kwargs["json"]
    assert sent_payload["model"] == "gemini-3-flash-preview"
    assert "تو ایجنت خودرو هستی" in sent_payload["input"]
    assert mock_http.post.call_args_list[0].kwargs["headers"]["x-goog-api-key"] == "fake-key-for-test"


def test_gemini_client_transcribe_rejects_bad_mime_and_sends_base64() -> None:
    client = GeminiClient(
        api_key="fake-key",
        model="gemini-3-flash-preview",
        fallback_models=[],
        interactions_url="https://example.test/interactions",
    )
    with pytest.raises(GeminiAPIError):
        client.transcribe_audio(b"abc", mime_type="text/plain")

    resp_200 = MagicMock(spec=httpx.Response)
    resp_200.status_code = 200
    resp_200.json.return_value = {
        "model": "gemini-3-flash-preview",
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": "پژو ۲۰۷"}]}],
    }
    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.__exit__.return_value = False
    mock_http.post.return_value = resp_200

    with patch("app.gemini_client.httpx.Client", return_value=mock_http):
        out = client.transcribe_audio(b"fake-audio", mime_type="audio/webm;codecs=opus")

    assert out == "پژو ۲۰۷"
    payload = mock_http.post.call_args.kwargs["json"]
    assert payload["input"][1]["type"] == "audio"
    assert payload["input"][1]["mime_type"] == "audio/webm"


def test_gemini_client_429_retry_wait_succeeds_second_round() -> None:
    client = GeminiClient(
        api_key="fake-key",
        model="gemini-4-hydrogen",
        fallback_models=["gemini-3-flash-preview"],
        interactions_url="https://example.test/interactions",
    )

    resp_503 = MagicMock(spec=httpx.Response)
    resp_503.status_code = 503
    resp_503.headers = {}
    resp_503.text = "high demand"

    resp_429 = MagicMock(spec=httpx.Response)
    resp_429.status_code = 429
    resp_429.headers = {}
    resp_429.text = "limit: 5 requests per minute on Free Tier. Please retry in 57s"

    resp_200 = MagicMock(spec=httpx.Response)
    resp_200.status_code = 200
    resp_200.headers = {}
    resp_200.json.return_value = {
        "model": "gemini-3-flash-preview",
        "steps": [
            {
                "type": "model_output",
                "content": [{"type": "text", "text": "پاسخ دور دوم"}],
            }
        ],
    }

    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.__exit__.return_value = False
    # دور اول: 503 روی hydrogen و 429 روی flash؛ دور دوم: 503 روی hydrogen و 200 روی flash
    mock_http.post.side_effect = [resp_503, resp_429, resp_503, resp_200]

    with patch("app.gemini_client.httpx.Client", return_value=mock_http), patch(
        "app.gemini_client.time.sleep"
    ) as mock_sleep:
        out = client.generate_text("سلام")

    assert out == "پاسخ دور دوم"
    assert client.last_model_used == "gemini-3-flash-preview"
    assert mock_http.post.call_count == 4
    # زمان انتظار پارس‌شده از "retry in 57s" باید به 58s (با حاشیه امن +1s و سقف 65s) برسد.
    slept_values = [call.args[0] for call in mock_sleep.call_args_list]
    assert 58.0 in slept_values

    # بررسی سقف 65s و پیش‌فرض 15s در _parse_retry_delay
    resp_hdr = MagicMock(spec=httpx.Response)
    resp_hdr.headers = {"Retry-After": "120"}
    resp_hdr.text = ""
    assert GeminiClient._parse_retry_delay(resp_hdr) == 65.0

    resp_empty = MagicMock(spec=httpx.Response)
    resp_empty.headers = {}
    resp_empty.text = "rate limited"
    assert GeminiClient._parse_retry_delay(resp_empty) == 15.0


def test_gemini_client_synthesize_speech_wav_and_pcm_wrap() -> None:
    import base64

    client = GeminiClient(
        api_key="fake-tts-key",
        model="gemini-3.1-flash-lite-preview",
        fallback_models=[],
    )

    # ۱) خروجی مستقیم audio/wav
    wav_bytes = b"RIFFxxxxWAVEfmt "
    resp_wav = MagicMock(spec=httpx.Response)
    resp_wav.status_code = 200
    resp_wav.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": "audio/wav",
                                "data": base64.b64encode(wav_bytes).decode("ascii"),
                            }
                        }
                    ]
                }
            }
        ]
    }

    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.__exit__.return_value = False
    mock_http.post.return_value = resp_wav

    with patch("app.gemini_client.httpx.Client", return_value=mock_http):
        out_bytes, out_mime = client.synthesize_speech("سلام!", voice_name="Kore")

    assert out_bytes == wav_bytes
    assert out_mime == "audio/wav"
    assert "gemini-3.8-flash-lite-tts:generateContent" in mock_http.post.call_args.args[0]
    sent_json = mock_http.post.call_args.kwargs["json"]
    assert sent_json["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert (
        sent_json["generationConfig"]["speechConfig"]["voiceConfig"][
            "prebuiltVoiceConfig"
        ]["voiceName"]
        == "Kore"
    )

    # ۲) خروجی خام PCM (audio/L16) باید به WAV دارای هدر RIFF تبدیل شود.
    pcm_raw = b"\x00\x00" * 160
    resp_pcm = MagicMock(spec=httpx.Response)
    resp_pcm.status_code = 200
    resp_pcm.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": "audio/L16;rate=24000",
                                "data": base64.b64encode(pcm_raw).decode("ascii"),
                            }
                        }
                    ]
                }
            }
        ]
    }
    mock_http.post.return_value = resp_pcm
    with patch("app.gemini_client.httpx.Client", return_value=mock_http):
        wrapped_bytes, wrapped_mime = client.synthesize_speech("تست صوت")

    assert wrapped_mime == "audio/wav"
    assert wrapped_bytes.startswith(b"RIFF")
    assert b"WAVE" in wrapped_bytes[:16]

    # ۳) fallback روی 429 از مدل اول TTS به مدل بعدی
    client_fb = GeminiClient(api_key="fake-tts-key", model="gemini-3.1-flash-lite-preview", fallback_models=[])
    client_fb.tts_model = "gemini-3.8-flash-lite-tts"
    client_fb.tts_fallback_models = ["gemini-3.8-flash-tts"]

    resp_429 = MagicMock(spec=httpx.Response)
    resp_429.status_code = 429
    resp_429.text = "quota exceeded"
    mock_http.post.side_effect = [resp_429, resp_wav]
    with patch("app.gemini_client._get_tts_http_client", return_value=mock_http):
        fb_bytes, fb_mime = client_fb.synthesize_speech("سلام مجدد")
    assert fb_bytes == wav_bytes
    assert fb_mime == "audio/wav"
    assert client_fb.last_model_used == "gemini-3.8-flash-tts"


def test_safety_gate_allows_unambiguous_model_to_make_inference_only_without_noise() -> None:
    phone = "+989120000001"

    # ۱) مدل کاملاً واضح بدون ذکر نام کارخانه (ساینا اتومات -> سایپا) باید پاس شود.
    saina_turns = [_turn("user", "من یه ساینا اتومات می‌خوام", 0)]
    saina_intent = ExtractedIntent(
        phone=phone,
        intent="prefer",
        make="سایپا",
        model="ساینا اتومات",
        complete=True,
    )
    assert safety_gate.check_post_call(phone, saina_turns, saina_intent).passed is True

    # ۲) تارا -> ایران خودرو باید پاس شود.
    tara_turns = [_turn("user", "تارا دنده‌ای دوست دارم", 0)]
    tara_intent = ExtractedIntent(
        phone=phone,
        intent="prefer",
        make="ایران خودرو",
        model="تارا",
        complete=True,
    )
    assert safety_gate.check_post_call(phone, tara_turns, tara_intent).passed is True

    # ۳) برند اشتباه برای مدل (ساینا -> تویوتا) همچنان باید با guessed_make رد شود.
    wrong_intent = ExtractedIntent(
        phone=phone,
        intent="prefer",
        make="تویوتا",
        model="ساینا اتومات",
        complete=True,
    )
    wrong_res = safety_gate.check_post_call(phone, saina_turns, wrong_intent)
    assert wrong_res.passed is False
    assert "guessed_make" in wrong_res.flags

    # ۴) در حضور نویز ([noise]) هیچ استنتاج برندی مجاز نیست.
    noisy_turns = [_turn("user", "[noise] ... ساینا ... [inaudible]", 0)]
    noisy_res = safety_gate.check_post_call(phone, noisy_turns, saina_intent)
    assert noisy_res.passed is False
    assert "guessed_make" in noisy_res.flags


# ---------------------------------------------------------------------------
# Daily Job dedup tests
# ---------------------------------------------------------------------------

def test_daily_job_skips_answered_optout_and_called_today(temp_db: Path) -> None:
    today_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    yesterday_iso = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(
        timespec="seconds"
    )

    # یک شماره eligible که همین امروز تماس گرفته شده (باید رد شود)
    db.add_phone_number("+989120000099", label="امروز تماس گرفته", flag="eligible")
    db.update_phone_flag("+989120000099", "eligible", today_iso)

    # یک شماره eligible که دیروز تماس گرفته شده (باید تماس گرفته شود)
    db.add_phone_number("+989120000098", label="دیروز تماس گرفته", flag="eligible")
    db.update_phone_flag("+989120000098", "eligible", yesterday_iso)

    called_numbers: list[str] = []

    def fake_runner(number: str, pv: str) -> dict:
        called_numbers.append(number)
        db.update_phone_flag(number, "answered", today_iso)
        return {"id": len(called_numbers), "prompt_version": pv}

    first = scheduler.run_daily_job(trigger_type="manual", call_runner=fake_runner)
    # 3 seeded eligible + 1 yesterday eligible = 4
    assert first["eligible_count"] == 4
    assert first["called_count"] == 4
    # answered seed + opt-out seed + called today = 3
    assert first["skipped_count"] == 3
    assert "+989120000004" not in called_numbers
    assert "+989120000005" not in called_numbers
    assert "+989120000099" not in called_numbers
    assert "+989120000098" in called_numbers

    # اجرای دوباره در همان روز: نباید هیچ شماره‌ای دوباره تماس گرفته شود
    called_numbers.clear()
    second = scheduler.run_daily_job(trigger_type="manual", call_runner=fake_runner)
    assert second["eligible_count"] == 0
    assert second["called_count"] == 0
    assert called_numbers == []
    assert len(db.list_job_runs()) == 2
