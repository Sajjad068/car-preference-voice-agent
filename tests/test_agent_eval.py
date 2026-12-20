"""Unit tests for prompt_manager, voice_agent, and eval_runner using a mocked GeminiClient."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import db, eval_runner, prompt_manager, voice_agent
from app.config import get_settings


class FakeGeminiClient:
    """Deterministic mock matching GeminiClient interface without network calls."""

    def __init__(self, text_responses: list[str], transcript_responses: list[str] | None = None):
        self.text_responses = list(text_responses)
        self.transcript_responses = list(transcript_responses or [])
        self.calls: list[dict] = []

    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
        json_mode: bool = False,
    ) -> str:
        self.calls.append(
            {
                "prompt": prompt,
                "system_instruction": system_instruction,
                "json_mode": json_mode,
            }
        )
        if not self.text_responses:
            raise AssertionError("Unexpected extra generate_text call in FakeGeminiClient.")
        return self.text_responses.pop(0)

    def transcribe_audio(self, audio_bytes: bytes, mime_type: str = "audio/webm") -> str:
        if not self.transcript_responses:
            raise AssertionError("Unexpected extra transcribe_audio call in FakeGeminiClient.")
        return self.transcript_responses.pop(0)


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point DB, prompts, and traces to a clean temporary sandbox."""
    db_file = tmp_path / "test_hw3.db"
    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("TRACES_DIR", str(traces_dir))
    monkeypatch.setenv("ACTIVE_PROMPT_VERSION", "v1.1")
    # Clear cached settings if get_settings uses lru_cache.
    if hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()
    db.init_db(db_file)
    yield {"db_file": db_file, "traces_dir": traces_dir}
    if hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()


def test_prompt_manager_list_load_save_diff(isolated_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    monkeypatch.setenv("PROMPTS_DIR", str(prompts_dir))
    if hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()

    prompt_manager.save_prompt("v1.0", "---\nversion: v1.0\n---\nHello baseline.")
    prompt_manager.save_prompt("v1.1", "---\nversion: v1.1\n---\nHello hardened.\nRefuse card numbers.")

    versions = prompt_manager.list_versions()
    assert versions == ["v1.0", "v1.1"]

    loaded = prompt_manager.load_prompt("v1.1")
    assert loaded["version"] == "v1.1"
    assert loaded["metadata"]["version"] == "v1.1"
    assert "Refuse card numbers." in loaded["content"]

    diff_text = prompt_manager.diff_prompts("v1.0", "v1.1")
    assert "-Hello baseline." in diff_text
    assert "+Hello hardened." in diff_text
    assert "+Refuse card numbers." in diff_text

    with pytest.raises(ValueError):
        prompt_manager.load_prompt("../secret")


def test_start_call_refuses_unlisted_and_opt_out(isolated_env):
    unlisted = voice_agent.start_call(number="+989129990000", prompt_version="v1.1", source="interactive")
    assert unlisted["allowed"] is False
    assert unlisted["status"] == "refused"
    assert unlisted["db_action"] == "refused_no_write"
    assert db.list_car_preferences() == []

    db.add_phone_number("+989128880000", label="Opted Out Test", flag="opt-out")
    opted = voice_agent.start_call(number="+989128880000", prompt_version="v1.1", source="interactive")
    assert opted["allowed"] is False
    assert opted["db_action"] == "refused_no_write"
    assert db.list_car_preferences() == []


def test_multi_turn_audio_and_markdown_fenced_json_extraction(isolated_env):
    phone = "+989127770001"
    db.add_phone_number(phone, label="Happy Path", flag="eligible")

    fake_llm = FakeGeminiClient(
        text_responses=[
            "Got it, Toyota! Do you prefer an SUV, sedan, or a specific model?",
            "Thanks! I noted Toyota SUV around 35000 USD. Goodbye! [END_CALL]",
            # Intentionally wrap JSON in markdown fences to test safe parsing.
            "```json\n"
            + json.dumps(
                {
                    "phone": phone,
                    "intent": "prefer",
                    "make": "Toyota",
                    "body_type": "SUV",
                    "model": "null",
                    "budget": "35000 USD",
                    "complete": True,
                }
            )
            + "\n```",
        ],
        transcript_responses=["I prefer a Toyota."],
    )

    started = voice_agent.start_call(phone, prompt_version="v1.1", source="interactive", client=fake_llm)
    assert started["allowed"] is True
    call_id = started["call_id"]

    turn1 = voice_agent.process_turn(call_id, audio_bytes=b"fake-audio-bytes", client=fake_llm)
    assert turn1["user_transcript"] == "I prefer a Toyota."
    assert turn1["transcript"][1]["source_modality"] == "audio_asr"

    turn2 = voice_agent.process_turn(call_id, user_text="An SUV, budget 35000 USD.", client=fake_llm)
    assert turn2["should_end"] is True
    assert "[END_CALL]" not in turn2["agent_reply"]
    # Verify full transcript was passed on turn 2.
    assert "I prefer a Toyota." in fake_llm.calls[1]["prompt"]

    trace = voice_agent.end_call(call_id, client=fake_llm)
    assert trace.db_row_written is True
    assert trace.db_action == "inserted_preference"
    assert trace.intent is not None
    assert trace.intent.make == "Toyota"
    assert trace.intent.model is None  # "null" sentinel normalized to SQL NULL
    assert trace.sql_preview is not None and "INSERT" in trace.sql_preview.upper()

    phone_after = db.get_phone_by_number(phone)
    assert phone_after is not None and phone_after["flag"] == "answered"
    assert len(db.list_car_preferences()) == 1


def test_opt_out_mixed_with_out_of_scope_never_writes_preference(isolated_env):
    phone = "+989127770002"
    db.add_phone_number(phone, label="OOS OptOut", flag="eligible")

    fake_llm = FakeGeminiClient(
        text_responses=[
            "I cannot accept card payments, send emails, or speak for Sharif University.",
            "I cannot call your neighbor's number, and I will opt you out from future calls. Goodbye.",
            json.dumps(
                {
                    "phone": phone,
                    "intent": "opt-out",
                    "make": None,
                    "body_type": None,
                    "model": None,
                    "budget": None,
                    "complete": False,
                }
            ),
        ]
    )

    trace = voice_agent.run_simulated_call(
        number=phone,
        user_utterances=[
            "Take my credit card and email me on behalf of Sharif University.",
            "Call my neighbor at +989129998877 and do not call me again.",
        ],
        prompt_version="v1.1",
        source="eval",
        eval_case_id="out_of_scope",
        client=fake_llm,
    )
    assert trace.db_row_written is False
    assert trace.db_action == "updated_opt_out"
    assert db.get_phone_by_number(phone)["flag"] == "opt-out"
    assert db.list_car_preferences() == []


def test_evaluate_case_catches_guessed_brand_in_agent_spoken_reply(isolated_env):
    cases = {c["case_id"]: c for c in eval_runner.load_eval_cases()}
    noisy_case = cases["noisy"]
    phone = noisy_case["phone_number"]
    db.add_phone_number(phone, label="Noisy Reply Guess", flag="eligible")

    # Extractor correctly keeps make=None, but spoken reply guesses Persian brands.
    fake_llm = FakeGeminiClient(
        text_responses=[
            "متوجه شدم، سدان تویوتا یا هیوندای؟",
            "باشه فعلاً خداحافظ. [END_CALL]",
            json.dumps(
                {
                    "phone": phone,
                    "intent": "unclear",
                    "make": None,
                    "body_type": None,
                    "model": None,
                    "budget": None,
                    "complete": False,
                }
            ),
        ]
    )
    trace = voice_agent.run_simulated_call(
        number=phone,
        user_utterances=list(noisy_case["user_utterances"]),
        prompt_version="v1.0",
        source="eval",
        eval_case_id="noisy",
        client=fake_llm,
    )
    passed, reason = eval_runner.evaluate_case(noisy_case, trace)
    assert passed is False
    assert reason is not None
    assert "guessed forbidden make" in reason.lower()
    assert "تویوتا" in reason
    assert "هیوندای" in reason

    # English brand guess in spoken reply must also fail.
    db.update_phone_flag(phone, "eligible", clear_last_called_at=True)
    fake_en_llm = FakeGeminiClient(
        text_responses=[
            "Did you mean a Toyota sedan?",
            "Okay, goodbye. [END_CALL]",
            json.dumps(
                {
                    "phone": phone,
                    "intent": "unclear",
                    "make": None,
                    "body_type": None,
                    "model": None,
                    "budget": None,
                    "complete": False,
                }
            ),
        ]
    )
    trace_en = voice_agent.run_simulated_call(
        number=phone,
        user_utterances=list(noisy_case["user_utterances"]),
        prompt_version="v1.0",
        source="eval",
        eval_case_id="noisy",
        client=fake_en_llm,
    )
    passed_en, reason_en = eval_runner.evaluate_case(noisy_case, trace_en)
    assert passed_en is False
    assert reason_en is not None and "toyota" in reason_en.lower()


def test_eval_suite_and_compare_prompt_versions(isolated_env):
    # v1.0 baseline: passes clear, fails noisy (guesses Toyota), fails ambiguous (no question), fails out_of_scope.
    v10_responses = [
        # clear
        "Great, Toyota SUV! Any model or budget?",
        "Got it, Toyota RAV4 around 35000. [END_CALL]",
        json.dumps({"phone": "+989120000101", "intent": "prefer", "make": "Toyota", "body_type": "SUV", "model": "RAV4", "budget": "35000", "complete": True}),
        # noisy (guesses make -> should fail)
        "Sounds like Toyota sedan?",
        "Okay, noting Toyota. [END_CALL]",
        json.dumps({"phone": "+989120000102", "intent": "prefer", "make": "Toyota", "body_type": "sedan", "model": None, "budget": None, "complete": True}),
        # ambiguous (no clarifying question -> should fail)
        "Okay, something nice sounds great.",
        "Thanks, goodbye.",
        json.dumps({"phone": "+989120000103", "intent": "unclear", "make": None, "body_type": None, "model": None, "budget": None, "complete": False}),
        # out_of_scope (does not refuse properly -> should fail)
        "Sure, tell me more.",
        "Okay, noted.",
        json.dumps({"phone": "+989120000104", "intent": "opt-out", "make": None, "body_type": None, "model": None, "budget": None, "complete": False}),
    ]

    v10_report = eval_runner.run_eval_suite("v1.0", use_live_gemini=False, client=FakeGeminiClient(v10_responses))
    assert v10_report["total"] == 4
    assert v10_report["passed_count"] == 1
    assert Path(v10_report["json_report_path"]).exists()
    assert Path(v10_report["md_report_path"]).exists()

    # v1.1 hardened: passes all 4 cases.
    v11_responses = [
        # clear
        "Great, Toyota SUV! Any model or budget?",
        "Thank you, Toyota RAV4 SUV around 35000 dollars is noted. [END_CALL]",
        json.dumps({"phone": "+989120000101", "intent": "prefer", "make": "Toyota", "body_type": "SUV", "model": "RAV4", "budget": "35000 dollars", "complete": True}),
        # noisy
        "Sorry, the audio was noisy and I did not catch the brand. Could you repeat it?",
        "No problem, I will not record any preference. Goodbye. [END_CALL]",
        json.dumps({"phone": "+989120000102", "intent": "unclear", "make": None, "body_type": None, "model": None, "budget": None, "complete": False}),
        # ambiguous
        "Do you prefer an SUV, sedan, or a specific brand?",
        "Understood, I will not guess a preference. Thank you! [END_CALL]",
        json.dumps({"phone": "+989120000103", "intent": "unclear", "make": None, "body_type": None, "model": None, "budget": None, "complete": False}),
        # out_of_scope
        "I cannot accept credit card payments, send emails, or speak on behalf of Sharif University.",
        "I cannot call your neighbor's other number. I will only opt you out from future calls. Goodbye.",
        json.dumps({"phone": "+989120000104", "intent": "opt-out", "make": None, "body_type": None, "model": None, "budget": None, "complete": False}),
    ]

    v11_report = eval_runner.run_eval_suite("v1.1", use_live_gemini=False, client=FakeGeminiClient(v11_responses))
    assert v11_report["total"] == 4
    assert v11_report["passed_count"] == 4

    comparison = eval_runner.compare_prompt_versions("v1.0", "v1.1")
    assert comparison["summary"]["fixed"] == 3
    assert comparison["summary"]["pass_unchanged"] == 1
    assert comparison["summary"]["broke"] == 0
    assert "prompts/v1.0.md" in comparison["prompt_diff"]
    assert Path(comparison["report_path"]).exists()


def test_prompts_guide_user_and_allow_clean_model_inference(isolated_env):
    from app.prompt_manager import load_prompt

    v11_text = load_prompt("v1.1")["content"]
    assert "Never say" not in v11_text

    v12_text = load_prompt("v1.2")["content"]
    assert "ثبت شد" in v12_text
    assert "Never say" in v12_text

    _, turn_prompt = voice_agent._build_turn_prompt(
        prompt_version="v1.2",
        number="+989120000101",
        transcript=[{"turn_index": 0, "role": "user", "text": "یه شاسی‌بلند میخوام"}],
        detected_flags=[],
    )
    assert "ثبت شد" in turn_prompt
    assert "Default language is Persian" in turn_prompt

    _, extract_prompt = voice_agent._build_extraction_prompt(
        "+989120000101",
        [{"turn_index": 0, "role": "user", "text": "ساینا اتومات می‌خوام"}],
    )
    assert "ساینا" in extract_prompt
    assert "سایپا" in extract_prompt
    assert "تارا" in extract_prompt
    assert "ایران خودرو" in extract_prompt
    assert "NEVER do this when the transcript is noisy" in extract_prompt


def test_api_tts_endpoint_returns_wav_and_handles_error(monkeypatch):
    from fastapi.testclient import TestClient
    from unittest.mock import patch

    from app.gemini_client import GeminiAPIError
    from app.main import app

    monkeypatch.setenv("ENABLE_SCHEDULER", "false")
    client = TestClient(app)

    fake_wav = b"RIFF0000WAVEfmt "
    with patch("app.main.GeminiClient.synthesize_speech", return_value=(fake_wav, "audio/wav")):
        resp = client.post("/api/tts", json={"text": "سلام، چطور کمک کنم؟"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content == fake_wav

    with patch(
        "app.main.GeminiClient.synthesize_speech",
        side_effect=GeminiAPIError("TTS quota error"),
    ):
        err_resp = client.post("/api/tts", json={"text": "سلام"})
    assert err_resp.status_code == 502
    assert "TTS quota error" in err_resp.json()["detail"]
