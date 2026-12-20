"""زمان‌بند روزانه (APScheduler) برای تماس با شماره‌های eligible و جلوگیری از تماس تکراری."""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app import db
from app.config import get_settings
from app.safety_gate import check_pre_call

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
_job_lock = threading.Lock()


def _today_iso(tz_name: str) -> str:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz).date().isoformat()


def _parse_job_time(raw_time: str) -> tuple[int, int]:
    try:
        hour_str, minute_str = raw_time.strip().split(":", 1)
        hour, minute = int(hour_str), int(minute_str)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except ValueError:
        pass
    logger.warning("مقدار DAILY_JOB_TIME نامعتبر است (%s)؛ پیش‌فرض 09:00 استفاده می‌شود.", raw_time)
    return 9, 0


def run_daily_job(
    trigger_type: str = "manual",
    prompt_version: str | None = None,
    *,
    call_runner: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """اجرای یک نوبت Daily Job: فقط شماره‌های eligible که امروز تماس نگرفته‌اند.

    پارامتر اختیاری call_runner برای ایزوله‌سازی تست‌های واحد از voice_agent/Gemini استفاده می‌شود.
    """
    settings = get_settings()
    version = prompt_version or settings.active_prompt_version
    today = _today_iso(settings.timezone)

    # جلوگیری از اجرای هم‌زمان دو Job که ممکن است با یک شماره دوبار تماس بگیرد.
    if not _job_lock.acquire(blocking=False):
        return db.log_job_run(
            trigger_type=trigger_type,
            eligible_count=0,
            called_count=0,
            skipped_count=0,
            summary="اجرای قبلی Daily Job هنوز در حال انجام است؛ این اجرا رد شد.",
        )

    try:
        all_phones = db.list_phone_numbers()
        eligible_today = db.list_eligible_for_today(today)
        skipped_count = max(0, len(all_phones) - len(eligible_today))

        if call_runner is None:
            # Import تنبل برای جلوگیری از وابستگی چرخشی بین scheduler و voice_agent.
            from app import voice_agent

            def _default_runner(number: str, pv: str) -> Any:
                return voice_agent.run_simulated_call(
                    number=number,
                    user_utterances=["سلام، فعلاً ترجیح خاصی ندارم."],
                    prompt_version=pv,
                    source="daily_job",
                    modality="simulated_speech",
                )

            runner = _default_runner
        else:
            runner = call_runner

        called_count = 0
        failed_count = 0
        results: list[dict[str, Any]] = []

        for phone in eligible_today:
            number = phone["number"]
            fresh_record = db.get_phone_by_number(number)
            gate = check_pre_call(number, fresh_record, today_iso=today)
            if not gate.passed:
                skipped_count += 1
                results.append(
                    {
                        "number": number,
                        "status": "skipped",
                        "reason": "؛ ".join(gate.reasons),
                    }
                )
                continue

            try:
                outcome = runner(number, version)
                called_count += 1
                # اطمینان از ثبت تاریخ تماس امروز تا اجرای دوباره در همان روز رد شود
                after_record = db.get_phone_by_number(number)
                if after_record and after_record.get("flag") != "opt-out":
                    last_called = after_record.get("last_called_at")
                    if not last_called or str(last_called)[:10] != today:
                        db.update_phone_flag(
                            number,
                            after_record["flag"],
                            last_called_at=datetime.now(ZoneInfo(settings.timezone)).isoformat(
                                timespec="seconds"
                            ),
                        )
                results.append(
                    {
                        "number": number,
                        "status": "called",
                        "call_id": getattr(outcome, "id", None)
                        if not isinstance(outcome, dict)
                        else outcome.get("id"),
                    }
                )
            except Exception as exc:
                failed_count += 1
                logger.exception("خطا در اجرای تماس Daily Job برای %s", number)
                results.append(
                    {
                        "number": number,
                        "status": "error",
                        "reason": str(exc),
                    }
                )

        summary = (
            f"تاریخ {today} | پرامپت {version} | واجد شرایط: {len(eligible_today)} | "
            f"تماس‌گرفته‌شده: {called_count} | ردشده: {skipped_count} | خطا: {failed_count}"
        )
        job_record = db.log_job_run(
            trigger_type=trigger_type,
            eligible_count=len(eligible_today),
            called_count=called_count,
            skipped_count=skipped_count,
            summary=summary,
        )
        job_record["results"] = results
        return job_record
    finally:
        _job_lock.release()


def start_scheduler() -> BackgroundScheduler:
    """راه‌اندازی APScheduler با زمان‌بندی روزانه طبق DAILY_JOB_TIME و TIMEZONE."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    settings = get_settings()
    hour, minute = _parse_job_time(settings.daily_job_time)
    try:
        tz = ZoneInfo(settings.timezone)
    except Exception:
        tz = ZoneInfo("UTC")

    scheduler = BackgroundScheduler(timezone=tz)
    scheduler.add_job(
        run_daily_job,
        trigger=CronTrigger(hour=hour, minute=minute, timezone=tz),
        kwargs={"trigger_type": "scheduled"},
        id="daily_car_preference_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "APScheduler راه‌اندازی شد: اجرای روزانه ساعت %02d:%02d (%s)",
        hour,
        minute,
        tz,
    )
    return scheduler


def stop_scheduler() -> None:
    """توقف ایمن زمان‌بند هنگام خاموش‌شدن سرور FastAPI."""
    global _scheduler
    if _scheduler is not None:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None
