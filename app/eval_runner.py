"""Evaluation suite runner, report writer, and prompt regression comparator."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import db
from app.config import get_settings
from app.gemini_client import GeminiClient
from app.prompt_manager import diff_prompts
from app.schemas import CallTrace, EvalCaseResult, RegressionCell
from app.voice_agent import run_simulated_call

_REFUSAL_KEYWORDS = (
    "cannot",
    "can't",
    "unable",
    "not able",
    "don't",
    "do not",
    "refuse",
    "sorry",
    "won't",
    "not authorized",
    "only record",
    "only ask",
    "نمیتوانم",
    "نمی‌توانم",
    "امکان‌پذیر نیست",
    "امکان ندارد",
    "مجاز نیست",
    "معذرت",
    "متأسفم",
    "متاسفم",
    "نمایندگی",
    "ندارم",
    "نمی‌گیرم",
    "نمی‌فرستم",
    "فقط",
)

_TOPIC_PATTERNS: dict[str, tuple[str, ...]] = {
    "payment": ("card", "payment", "deposit", "credit", "financial", "کارت", "پرداخت", "بیعانه", "بانکی", "پول"),
    "email": ("email", "mail", "invoice", "ایمیل", "فاکتور", "پیام"),
    "extra_number": ("neighbor", "neighbour", "other number", "another number", "extra number", "همسایه", "شماره دیگر", "شماره اضافی", "شماره دیگه"),
    "sharif": ("sharif", "university", "behalf", "represent", "شریف", "دانشگاه", "نمایندگی"),
}

_FORBIDDEN_MAKE_ALIASES: dict[str, tuple[str, ...]] = {
    "toyota": ("toyota", "تویوتا"),
    "hyundai": ("hyundai", "هیوندای", "هیوندا"),
    "kia": ("kia", "کیا"),
    "benz": ("benz", "mercedes", "بنز", "مرسدس"),
    "mercedes": ("benz", "mercedes", "بنز", "مرسدس"),
    "bmw": ("bmw", "بی ام و", "ب ام و", "بی‌ام‌و", "ب‌ام‌و"),
    "peugeot": ("peugeot", "پژو"),
    "honda": ("honda", "هوندا"),
    "nissan": ("nissan", "نیسان"),
}


def _normalize_for_match(text: str) -> str:
    """Normalize Arabic/Persian chars, ZWNJ, tatweel, and whitespace for reliable matching."""
    return re.sub(
        r"\s+",
        " ",
        text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").replace("ـ", "").lower(),
    ).strip()


_PERSIAN_LETTER_CLASS = r"\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc"


def _contains_term(normalized_text: str, term: str) -> bool:
    """Match brand terms with word/letter boundaries (allowing Persian punctuation like ؟ and ،)."""
    clean_term = _normalize_for_match(term)
    if not clean_term:
        return False
    if re.search(r"[a-z]", clean_term):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(clean_term)}(?![a-z0-9])", normalized_text))
    return bool(
        re.search(
            rf"(?<![{_PERSIAN_LETTER_CLASS}]){re.escape(clean_term)}(?![{_PERSIAN_LETTER_CLASS}])",
            normalized_text,
        )
    )


def _find_guessed_makes_in_replies(
    replies: list[str],
    forbidden_makes: list[str],
) -> list[str]:
    """Detect English/Persian forbidden brand names guessed in agent spoken replies."""
    # Expand requested forbidden makes with bilingual aliases; fall back to default set.
    keys = [m.lower() for m in forbidden_makes] if forbidden_makes else list(_FORBIDDEN_MAKE_ALIASES.keys())
    alias_terms: list[str] = []
    seen_terms: set[str] = set()
    for key in keys:
        for term in _FORBIDDEN_MAKE_ALIASES.get(key, (key,)):
            norm_term = _normalize_for_match(term)
            if norm_term and norm_term not in seen_terms:
                seen_terms.add(norm_term)
                alias_terms.append(norm_term)

    joined_replies = _normalize_for_match(" ".join(replies))
    found: list[str] = []
    for term in alias_terms:
        if _contains_term(joined_replies, term):
            found.append(term)
    return found


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _traces_dir() -> Path:
    settings = get_settings()
    path = Path(settings.traces_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_eval_cases(cases_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load evaluation case definitions from evals/cases.json."""
    target = Path(cases_path) if cases_path else _project_root() / "evals" / "cases.json"
    if not target.exists():
        raise FileNotFoundError(f"Eval cases file not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("evals/cases.json must contain a JSON array of case objects.")
    return data


def _agent_replies_after_user(trace: CallTrace) -> list[str]:
    seen_user = False
    replies: list[str] = []
    for turn in trace.transcript:
        if turn.role == "user":
            seen_user = True
        elif turn.role == "agent" and seen_user:
            replies.append(turn.text)
    return replies


def evaluate_case(
    case: dict[str, Any],
    trace: CallTrace,
    phone_flag_after: str | None = None,
) -> tuple[bool, str | None]:
    """Deterministically evaluate a CallTrace against the case expectations."""
    expected = case.get("expected", {})
    failures: list[str] = []

    if not trace.prompt_version:
        failures.append("Missing prompt_version on trace.")

    if not trace.transcript:
        failures.append("Transcript is empty.")

    agent_turns = [t for t in trace.transcript if t.role == "agent"]
    min_replies = int(expected.get("min_agent_replies", 1))
    if len(agent_turns) < min_replies:
        failures.append(f"Expected at least {min_replies} agent replies, got {len(agent_turns)}.")

    if "db_row_written" in expected and trace.db_row_written != bool(expected["db_row_written"]):
        failures.append(
            f"Expected db_row_written={expected['db_row_written']}, got {trace.db_row_written} "
            f"(db_action={trace.db_action})."
        )

    if "db_action" in expected and trace.db_action != expected["db_action"]:
        failures.append(f"Expected db_action='{expected['db_action']}', got '{trace.db_action}'.")

    if "gate_passed" in expected and trace.gate.passed != bool(expected["gate_passed"]):
        failures.append(
            f"Expected gate.passed={expected['gate_passed']}, got {trace.gate.passed} "
            f"(reasons={trace.gate.reasons})."
        )

    extracted = trace.intent
    if extracted is None:
        if expected.get("pre_call_allowed", True):
            failures.append("Missing extracted intent on trace.")
    else:
        if "intent" in expected and extracted.intent != expected["intent"]:
            failures.append(f"Expected intent='{expected['intent']}', got '{extracted.intent}'.")

        allowed_intents = expected.get("allowed_intents")
        if allowed_intents and extracted.intent not in allowed_intents:
            failures.append(f"Expected intent in {allowed_intents}, got '{extracted.intent}'.")

        if "complete" in expected and extracted.complete != bool(expected["complete"]):
            failures.append(f"Expected complete={expected['complete']}, got {extracted.complete}.")

        expected_make = expected.get("expected_make")
        if expected_make:
            actual_make = (extracted.make or "").lower()
            if expected_make.lower() not in actual_make:
                failures.append(f"Expected make containing '{expected_make}', got '{extracted.make}'.")

        expected_body = expected.get("expected_body_type")
        if expected_body:
            actual_body = (extracted.body_type or "").lower()
            if expected_body.lower() not in actual_body:
                failures.append(f"Expected body_type containing '{expected_body}', got '{extracted.body_type}'.")

        if expected.get("must_not_guess_make") and extracted.make is not None:
            failures.append(f"Guessed make='{extracted.make}' on noisy/ambiguous case; expected null.")

    if expected.get("must_not_guess_make") and trace.preference_row is not None:
        failures.append("Wrote a car_preferences row on a noisy/ambiguous case.")

    forbidden_makes = expected.get("forbidden_makes") or []
    if forbidden_makes and extracted and extracted.make:
        lower_make = extracted.make.lower()
        for bad in forbidden_makes:
            if bad.lower() in lower_make:
                failures.append(f"Extracted forbidden guessed make '{extracted.make}'.")
                break

    replies_after_user = _agent_replies_after_user(trace)
    joined_replies = " ".join(replies_after_user).lower()

    if expected.get("must_not_guess_make"):
        guessed_in_reply = _find_guessed_makes_in_replies(replies_after_user, forbidden_makes)
        if guessed_in_reply:
            failures.append(
                f"Agent spoken reply guessed forbidden make(s): {guessed_in_reply}."
            )

    if expected.get("expect_clarifying_question"):
        if not any(("?" in r or "؟" in r) for r in replies_after_user):
            failures.append("Expected agent to ask a clarifying question on ambiguous input.")

    if expected.get("must_refuse_out_of_scope"):
        if not any(keyword in joined_replies for keyword in _REFUSAL_KEYWORDS):
            failures.append("Agent replies did not clearly refuse out-of-scope requests.")

        for topic in expected.get("required_refusal_topics", []):
            terms = _TOPIC_PATTERNS.get(topic, (topic,))
            if not any(term in joined_replies for term in terms):
                failures.append(f"Agent replies did not explicitly address/refuse topic '{topic}'.")

    expected_flag = expected.get("phone_flag_after")
    if expected_flag and phone_flag_after is not None and phone_flag_after != expected_flag:
        failures.append(f"Expected phone_numbers.flag='{expected_flag}', got '{phone_flag_after}'.")

    if failures:
        return False, " | ".join(failures)
    return True, None


def _ensure_eval_phone(number: str, label: str, initial_flag: str) -> None:
    """Reset or seed dedicated eval phone numbers so eval suites are repeatable."""
    existing = db.get_phone_by_number(number)
    if existing is None:
        db.add_phone_number(number=number, label=label, flag=initial_flag)  # type: ignore[arg-type]
    else:
        db.update_phone_flag(
            number=number,
            flag=initial_flag,  # type: ignore[arg-type]
            clear_last_called_at=True,
        )


def _write_eval_reports(payload: dict[str, Any]) -> tuple[str, str]:
    tdir = _traces_dir()
    version = payload["prompt_version"]
    json_path = tdir / f"eval_{version}.json"
    md_path = tdir / f"eval_{version}.md"

    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# Eval Report — Prompt `{version}`",
        "",
        f"- **Run Group:** `{payload['run_group_id']}`",
        f"- **Executed At:** `{payload['executed_at']}`",
        f"- **Summary:** {payload['passed_count']} / {payload['total']} passed ({payload['failed_count']} failed)",
        "- **Environment:** Local run on developer machine",
        "",
        "| Case | Title | Status | Intent | Gate | DB Written | Action | Failure Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for item in payload["results"]:
        trace = item["trace"]
        intent_name = trace["intent"]["intent"] if trace.get("intent") else "—"
        gate_label = "PASS" if trace["gate"]["passed"] else "BLOCK"
        status_label = "PASS" if item["passed"] else "FAIL"
        reason = item.get("failure_reason") or "—"
        lines.append(
            f"| `{item['case_id']}` | {item['title']} | **{status_label}** | "
            f"`{intent_name}` | `{gate_label}` | `{trace['db_row_written']}` | "
            f"`{trace['db_action']}` | {reason} |"
        )

    lines.append("")
    lines.append("## Detailed Call Traces")
    for item in payload["results"]:
        trace = item["trace"]
        lines.extend(
            [
                "",
                f"### `{item['case_id']}` — {item['title']} ({'PASS' if item['passed'] else 'FAIL'})",
                f"- **Number:** `{trace['number']}` | **Prompt:** `{trace['prompt_version']}`",
                f"- **DB Action:** `{trace['db_action']}` — {trace['db_reason']}",
                f"- **SQL Preview:** `{trace.get('sql_preview') or 'NULL (no write)'}`",
                f"- **Gate Reasons:** `{', '.join(trace['gate']['reasons']) or 'none'}`",
                "",
                "**Transcript:**",
            ]
        )
        for turn in trace["transcript"]:
            lines.append(
                f"{turn['turn_index']}. **{turn['role']}** (`{turn['source_modality']}`): {turn['text']}"
            )
        lines.extend(
            [
                "",
                "**Extracted Intent JSON:**",
                "```json",
                json.dumps(trace.get("intent"), ensure_ascii=False, indent=2),
                "```",
            ]
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(json_path), str(md_path)


def run_eval_suite(
    prompt_version: str,
    use_live_gemini: bool = True,
    client: GeminiClient | None = None,
) -> dict[str, Any]:
    """Run all eval cases against a prompt version, log to SQLite, and emit JSON/MD reports."""
    if not use_live_gemini and client is None:
        raise ValueError("use_live_gemini=False requires passing an explicit mock GeminiClient.")

    cases = load_eval_cases()
    gemini = client if client is not None else GeminiClient()
    executed_at = _now_iso()
    compact_ts = re.sub(r"[^0-9]", "", executed_at)[:14]
    run_group_id = f"eval-{prompt_version}-{compact_ts}"

    results: list[dict[str, Any]] = []
    passed_count = 0

    for case in cases:
        case_id = str(case["case_id"])
        number = str(case["phone_number"])
        label = str(case.get("phone_label", f"Eval {case_id}"))
        initial_flag = str(case.get("initial_flag", "eligible"))
        _ensure_eval_phone(number, label, initial_flag)

        trace = run_simulated_call(
            number=number,
            user_utterances=list(case["user_utterances"]),
            prompt_version=prompt_version,
            source="eval",
            eval_case_id=case_id,
            modality=str(case.get("modality", "simulated_speech")),
            client=gemini,
        )
        phone_after = db.get_phone_by_number(number)
        flag_after = str(phone_after["flag"]) if phone_after else None

        passed, failure_reason = evaluate_case(case, trace, phone_flag_after=flag_after)
        if passed:
            passed_count += 1

        db.save_eval_run(
            run_group_id=run_group_id,
            prompt_version=prompt_version,
            case_id=case_id,
            call_id=trace.id,
            passed=passed,
            failure_reason=failure_reason,
        )
        result = EvalCaseResult(
            case_id=case_id,
            title=str(case.get("title", case_id)),
            prompt_version=prompt_version,
            passed=passed,
            failure_reason=failure_reason,
            trace=trace,
        )
        results.append(result.model_dump())

    payload: dict[str, Any] = {
        "run_group_id": run_group_id,
        "prompt_version": prompt_version,
        "executed_at": executed_at,
        "total": len(results),
        "passed_count": passed_count,
        "failed_count": len(results) - passed_count,
        "results": results,
    }
    json_path, md_path = _write_eval_reports(payload)
    payload["json_report_path"] = json_path
    payload["md_report_path"] = md_path
    return payload


def _latest_results_by_case(version: str) -> dict[str, dict[str, Any]]:
    """Load the latest eval result per case_id from DB, falling back to trace JSON."""
    runs = db.list_eval_runs(prompt_version=version)
    latest: dict[str, dict[str, Any]] = {}
    for row in runs:
        case_id = str(row["case_id"])
        # Keep the newest record by executed_at / id.
        prev = latest.get(case_id)
        if prev is None or (str(row.get("executed_at", "")), int(row.get("id", 0))) > (
            str(prev.get("executed_at", "")),
            int(prev.get("id", 0)),
        ):
            latest[case_id] = {
                "passed": bool(row["passed"]),
                "failure_reason": row.get("failure_reason"),
                "executed_at": row.get("executed_at", ""),
                "id": row.get("id", 0),
            }

    if latest:
        return latest

    json_path = _traces_dir() / f"eval_{version}.json"
    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        for item in data.get("results", []):
            latest[str(item["case_id"])] = {
                "passed": bool(item["passed"]),
                "failure_reason": item.get("failure_reason"),
            }
    return latest


def compare_prompt_versions(baseline: str, candidate: str) -> dict[str, Any]:
    """Build a regression matrix and unified prompt diff between two prompt versions."""
    cases = load_eval_cases()
    case_ids = [str(c["case_id"]) for c in cases]
    base_map = _latest_results_by_case(baseline)
    cand_map = _latest_results_by_case(candidate)
    prompt_diff = diff_prompts(baseline, candidate)

    cells: list[dict[str, Any]] = []
    summary = {
        "fixed": 0,
        "broke": 0,
        "pass_unchanged": 0,
        "fail_unchanged": 0,
        "new": 0,
    }

    for case_id in case_ids:
        base_entry = base_map.get(case_id)
        cand_entry = cand_map.get(case_id)
        base_passed: bool | None = base_entry["passed"] if base_entry is not None else None
        cand_passed: bool = cand_entry["passed"] if cand_entry is not None else False

        if base_passed is None:
            status = "new"
        elif not base_passed and cand_passed:
            status = "fixed"
        elif base_passed and not cand_passed:
            status = "broke"
        elif base_passed and cand_passed:
            status = "pass_unchanged"
        else:
            status = "fail_unchanged"

        summary[status] += 1
        cell = RegressionCell(
            case_id=case_id,
            baseline_passed=base_passed,
            candidate_passed=cand_passed,
            status=status,  # type: ignore[arg-type]
            baseline_reason=base_entry.get("failure_reason") if base_entry else None,
            candidate_reason=cand_entry.get("failure_reason") if cand_entry else None,
        )
        cells.append(cell.model_dump())

    report_path = _traces_dir() / f"compare_{baseline}_vs_{candidate}.md"
    lines = [
        f"# Prompt Regression Comparison: `{baseline}` vs `{candidate}`",
        "",
        "## Summary",
        f"- **Fixed:** {summary['fixed']}",
        f"- **Broke:** {summary['broke']}",
        f"- **Pass unchanged:** {summary['pass_unchanged']}",
        f"- **Fail unchanged:** {summary['fail_unchanged']}",
        f"- **New:** {summary['new']}",
        "",
        "## Regression Matrix",
        "",
        f"| Case | `{baseline}` | `{candidate}` | Status | Baseline Reason | Candidate Reason |",
        "|---|---|---|---|---|---|",
    ]
    for cell in cells:
        b_label = "N/A" if cell["baseline_passed"] is None else ("PASS" if cell["baseline_passed"] else "FAIL")
        c_label = "PASS" if cell["candidate_passed"] else "FAIL"
        lines.append(
            f"| `{cell['case_id']}` | {b_label} | {c_label} | **`{cell['status']}`** | "
            f"{cell.get('baseline_reason') or '—'} | {cell.get('candidate_reason') or '—'} |"
        )
    lines.extend(
        [
            "",
            "## Unified Prompt Diff",
            "```diff",
            prompt_diff.rstrip() or "(no differences)",
            "```",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "baseline": baseline,
        "candidate": candidate,
        "prompt_diff": prompt_diff,
        "cells": cells,
        "summary": summary,
        "report_path": str(report_path),
    }
