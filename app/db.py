"""لایه پایگاه داده SQLite مطابق اسکیمای ARCHITECTURE.md §4 و قرارداد §5."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.schemas import ExtractedIntent, PhoneFlag

# داده‌های اولیه فقط زمانی درج می‌شوند که جدول phone_numbers کاملاً خالی باشد
# تا کاربر بلافاصله شماره‌های eligible، answered و opt-out را برای آزمایش ببیند.
SEED_PHONE_NUMBERS: list[tuple[str, str, PhoneFlag, int | None]] = [
    ("+989120000001", "سجاد رضایی (نمونه مجاز ۱)", "eligible", None),
    ("+989120000002", "مریم محمدی (نمونه مجاز ۲)", "eligible", None),
    ("+989120000003", "علی کریمی (نمونه مجاز ۳)", "eligible", None),
    ("+989120000004", "زهرا حسینی (قبلاً پاسخ داده)", "answered", 1),
    ("+989120000005", "رضا احمدی (لغو تماس)", "opt-out", None),
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resolve_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    return get_settings().db_path


def _clean_nullable(value: str | None) -> str | None:
    """مقادیر خالی یا شبه‌خالی را به None تبدیل می‌کند تا در SQLite به صورت NULL ذخیره شوند."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in {"null", "none", "n/a", "unknown"}:
        return None
    return cleaned


def _sql_literal(value: Any) -> str:
    """قالب‌بندی امن برای پیش‌نمایش خوانای دستور SQL اجراشده (فقط برای نمایش Trace)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def get_conn(db_path: str | Path | None = None) -> sqlite3.Connection:
    """اتصال SQLite با row_factory=sqlite3.Row و فعال‌سازی کلیدهای خارجی برمی‌گرداند."""
    path = _resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    # SQLite به صورت پیش‌فرض foreign keyها را چک نمی‌کند.
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path | None = None) -> None:
    """ساخت جداول مطابق ARCHITECTURE.md §4 و seed اولیه فقط در صورت خالی‌بودن جدول شماره‌ها."""
    conn = get_conn(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS phone_numbers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                number TEXT UNIQUE NOT NULL,
                label TEXT,
                flag TEXT NOT NULL CHECK(flag IN ('eligible', 'answered', 'opt-out')),
                last_called_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                eligible_count INTEGER NOT NULL,
                called_count INTEGER NOT NULL,
                skipped_count INTEGER NOT NULL,
                summary TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_number_id INTEGER,
                number TEXT NOT NULL,
                source TEXT NOT NULL,
                eval_case_id TEXT,
                prompt_version TEXT NOT NULL,
                status TEXT NOT NULL,
                transcript_json TEXT NOT NULL,
                intent_json TEXT,
                gate_passed INTEGER,
                gate_reasons_json TEXT NOT NULL,
                db_row_written INTEGER NOT NULL DEFAULT 0,
                db_action TEXT NOT NULL,
                db_reason TEXT NOT NULL,
                sql_preview TEXT,
                started_at TEXT NOT NULL,
                ended_at TEXT
            );

            CREATE TABLE IF NOT EXISTS car_preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id INTEGER NOT NULL UNIQUE REFERENCES calls(id),
                number TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                intent TEXT NOT NULL CHECK(intent IN ('prefer', 'none', 'opt-out', 'unclear')),
                make TEXT,
                body_type TEXT,
                model TEXT,
                budget TEXT,
                complete INTEGER NOT NULL CHECK(complete IN (0, 1)),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS eval_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_group_id TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                case_id TEXT NOT NULL,
                call_id INTEGER REFERENCES calls(id),
                passed INTEGER NOT NULL,
                failure_reason TEXT,
                executed_at TEXT NOT NULL
            );
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM phone_numbers").fetchone()[0]
        if count == 0:
            now = datetime.now(timezone.utc)
            now_iso = now.isoformat(timespec="seconds")
            for number, label, flag, days_ago in SEED_PHONE_NUMBERS:
                last_called = (
                    (now - timedelta(days=days_ago)).isoformat(timespec="seconds")
                    if days_ago is not None
                    else None
                )
                conn.execute(
                    """
                    INSERT INTO phone_numbers (number, label, flag, last_called_at, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (number, label, flag, last_called, now_iso),
                )
        conn.commit()
    finally:
        conn.close()


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def list_phone_numbers(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT * FROM phone_numbers ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_phone_by_number(
    number: str, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    cleaned = number.strip()
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM phone_numbers WHERE number = ?", (cleaned,)
        ).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def add_phone_number(
    number: str,
    label: str = "",
    flag: PhoneFlag = "eligible",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    cleaned = number.strip()
    if not cleaned:
        raise ValueError("شماره تلفن نمی‌تواند خالی باشد.")
    if flag not in {"eligible", "answered", "opt-out"}:
        raise ValueError(f"مقدار نامعتبر برای flag: {flag}")

    now_iso = _utc_now_iso()
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO phone_numbers (number, label, flag, last_called_at, created_at)
            VALUES (?, ?, ?, NULL, ?)
            """,
            (cleaned, label.strip() or None, flag, now_iso),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM phone_numbers WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def update_phone_flag(
    number: str,
    flag: PhoneFlag,
    last_called_at: str | None = None,
    *,
    clear_last_called_at: bool = False,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    cleaned = number.strip()
    if flag not in {"eligible", "answered", "opt-out"}:
        raise ValueError(f"مقدار نامعتبر برای flag: {flag}")

    conn = get_conn(db_path)
    try:
        existing = conn.execute(
            "SELECT * FROM phone_numbers WHERE number = ?", (cleaned,)
        ).fetchone()
        if existing is None:
            return None

        if clear_last_called_at:
            conn.execute(
                "UPDATE phone_numbers SET flag = ?, last_called_at = NULL WHERE number = ?",
                (flag, cleaned),
            )
        elif last_called_at is not None:
            conn.execute(
                "UPDATE phone_numbers SET flag = ?, last_called_at = ? WHERE number = ?",
                (flag, last_called_at, cleaned),
            )
        else:
            conn.execute(
                "UPDATE phone_numbers SET flag = ? WHERE number = ?",
                (flag, cleaned),
            )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM phone_numbers WHERE number = ?", (cleaned,)
        ).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def list_eligible_for_today(
    today_iso: str, db_path: str | Path | None = None
) -> list[dict[str, Any]]:
    """فقط شماره‌های eligible که امروز (بر اساس پیشوند YYYY-MM-DD) تماس نگرفته‌اند."""
    day_prefix = today_iso.strip()[:10]
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM phone_numbers
            WHERE flag = 'eligible'
              AND (last_called_at IS NULL OR substr(last_called_at, 1, 10) != ?)
            ORDER BY id ASC
            """,
            (day_prefix,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def create_call(
    number: str,
    prompt_version: str,
    source: str = "interactive",
    phone_number_id: int | None = None,
    eval_case_id: str | None = None,
    status: str = "in_progress",
    transcript: list[dict[str, Any]] | None = None,
    gate_passed: bool | None = None,
    gate_reasons: list[str] | None = None,
    db_action: str = "pending",
    db_reason: str = "تماس در حال انجام است.",
    started_at: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO calls (
                phone_number_id, number, source, eval_case_id, prompt_version,
                status, transcript_json, intent_json, gate_passed, gate_reasons_json,
                db_row_written, db_action, db_reason, sql_preview, started_at, ended_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, ?, ?, NULL, ?, NULL)
            """,
            (
                phone_number_id,
                number.strip(),
                source,
                eval_case_id,
                prompt_version,
                status,
                json.dumps(transcript or [], ensure_ascii=False),
                None if gate_passed is None else (1 if gate_passed else 0),
                json.dumps(gate_reasons or [], ensure_ascii=False),
                db_action,
                db_reason,
                started_at or _utc_now_iso(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_call_transcript(
    call_id: int,
    transcript: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            "UPDATE calls SET transcript_json = ? WHERE id = ?",
            (json.dumps(transcript, ensure_ascii=False), call_id),
        )
        conn.commit()
    finally:
        conn.close()


def finalize_call(
    call_id: int,
    status: str,
    intent_dict: dict[str, Any] | None,
    gate_passed: bool,
    gate_reasons: list[str],
    db_row_written: bool,
    db_action: str,
    db_reason: str,
    sql_preview: str | None,
    db_path: str | Path | None = None,
) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            UPDATE calls
            SET status = ?,
                intent_json = ?,
                gate_passed = ?,
                gate_reasons_json = ?,
                db_row_written = ?,
                db_action = ?,
                db_reason = ?,
                sql_preview = ?,
                ended_at = ?
            WHERE id = ?
            """,
            (
                status,
                json.dumps(intent_dict, ensure_ascii=False)
                if intent_dict is not None
                else None,
                1 if gate_passed else 0,
                json.dumps(gate_reasons, ensure_ascii=False),
                1 if db_row_written else 0,
                db_action,
                db_reason,
                sql_preview,
                _utc_now_iso(),
                call_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def insert_car_preference(
    call_id: int,
    number: str,
    prompt_version: str,
    intent: ExtractedIntent,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any], str]:
    """دقیقاً یک ردیف در car_preferences درج کرده و فیلدهای خالی را NULL نگه می‌دارد."""
    make = _clean_nullable(intent.make)
    body_type = _clean_nullable(intent.body_type)
    model = _clean_nullable(intent.model)
    budget = _clean_nullable(intent.budget)
    complete_int = 1 if intent.complete else 0
    created_at = _utc_now_iso()
    cleaned_number = number.strip()

    sql_preview = (
        "INSERT INTO car_preferences "
        "(call_id, number, prompt_version, intent, make, body_type, model, budget, complete, created_at) "
        f"VALUES ({_sql_literal(call_id)}, {_sql_literal(cleaned_number)}, "
        f"{_sql_literal(prompt_version)}, {_sql_literal(intent.intent)}, "
        f"{_sql_literal(make)}, {_sql_literal(body_type)}, {_sql_literal(model)}, "
        f"{_sql_literal(budget)}, {_sql_literal(complete_int)}, {_sql_literal(created_at)});"
    )

    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO car_preferences (
                call_id, number, prompt_version, intent,
                make, body_type, model, budget, complete, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                call_id,
                cleaned_number,
                prompt_version,
                intent.intent,
                make,
                body_type,
                model,
                budget,
                complete_int,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM car_preferences WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row), sql_preview
    finally:
        conn.close()


def _hydrate_call_row(
    row: sqlite3.Row, pref_row: sqlite3.Row | None
) -> dict[str, Any]:
    data = dict(row)
    transcript = json.loads(data.get("transcript_json") or "[]")
    intent = json.loads(data["intent_json"]) if data.get("intent_json") else None
    gate_reasons = json.loads(data.get("gate_reasons_json") or "[]")
    gate_passed = (
        bool(data["gate_passed"]) if data.get("gate_passed") is not None else False
    )

    data["transcript"] = transcript
    data["intent"] = intent
    data["gate_reasons"] = gate_reasons
    data["gate"] = {
        "passed": gate_passed,
        "reasons": gate_reasons,
        "flags": [],
    }
    data["db_row_written"] = bool(data.get("db_row_written"))
    data["preference_row"] = dict(pref_row) if pref_row is not None else None
    return data


def get_call_trace(
    call_id: int, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        if row is None:
            return None
        pref_row = conn.execute(
            "SELECT * FROM car_preferences WHERE call_id = ?", (call_id,)
        ).fetchone()
        return _hydrate_call_row(row, pref_row)
    finally:
        conn.close()


def list_call_traces(
    limit: int = 50,
    source: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        if source:
            rows = conn.execute(
                "SELECT * FROM calls WHERE source = ? ORDER BY id DESC LIMIT ?",
                (source, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()

        if not rows:
            return []

        call_ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in call_ids)
        pref_rows = conn.execute(
            f"SELECT * FROM car_preferences WHERE call_id IN ({placeholders})",
            call_ids,
        ).fetchall()
        prefs_by_call_id = {p["call_id"]: p for p in pref_rows}

        return [
            _hydrate_call_row(r, prefs_by_call_id.get(r["id"])) for r in rows
        ]
    finally:
        conn.close()


def list_car_preferences(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM car_preferences ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def log_job_run(
    trigger_type: str,
    eligible_count: int,
    called_count: int,
    skipped_count: int,
    summary: str,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    run_at = _utc_now_iso()
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO job_runs (
                run_at, trigger_type, eligible_count, called_count, skipped_count, summary
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (run_at, trigger_type, eligible_count, called_count, skipped_count, summary),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM job_runs WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_job_runs(
    limit: int = 20, db_path: str | Path | None = None
) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM job_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def save_eval_run(
    run_group_id: str,
    prompt_version: str,
    case_id: str,
    call_id: int | None,
    passed: bool,
    failure_reason: str | None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    executed_at = _utc_now_iso()
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO eval_runs (
                run_group_id, prompt_version, case_id, call_id, passed, failure_reason, executed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_group_id,
                prompt_version,
                case_id,
                call_id,
                1 if passed else 0,
                failure_reason,
                executed_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM eval_runs WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        result = dict(row)
        result["passed"] = bool(result["passed"])
        return result
    finally:
        conn.close()


def list_eval_runs(
    prompt_version: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        if prompt_version:
            rows = conn.execute(
                "SELECT * FROM eval_runs WHERE prompt_version = ? ORDER BY id DESC",
                (prompt_version,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY id DESC"
            ).fetchall()
        results = []
        for r in rows:
            item = dict(r)
            item["passed"] = bool(item["passed"])
            results.append(item)
        return results
    finally:
        conn.close()
