"""کلاینت Gemini Interactions API (v1beta/interactions) با پشتیبانی fallback و ثبت مدل استفاده‌شده."""

from __future__ import annotations

import base64
import io
import logging
import math
import re
import time
import wave
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

# کدهای وضعیت موقت که در آن‌ها تلاش مجدد یا fallback روی مدل بعدی منطقی است.
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_RETRY_WAIT_SECONDS = 65.0
_DEFAULT_429_WAIT_SECONDS = 15.0
_MAX_RATE_LIMIT_RETRY_ROUNDS = 2  # حداکثر ۲ دور تلاش مجدد پس از دور اول روی خطای 429
_RETRY_IN_RE = re.compile(r"retry\s+in\s+(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
_DAILY_QUOTA_RE = re.compile(r"(per\s+day|retry\s+in\s+\d+(?:\.\d+)?\s*[hm])", re.IGNORECASE)
_SHARED_TTS_CLIENT: httpx.Client | None = None


def _get_tts_http_client(timeout_seconds: float) -> httpx.Client:
    """نگهداری اتصال keep-alive برای حذف تاخیر TLS handshake در نوبت‌های پیاپی TTS."""
    global _SHARED_TTS_CLIENT
    if _SHARED_TTS_CLIENT is None or _SHARED_TTS_CLIENT.is_closed:
        _SHARED_TTS_CLIENT = httpx.Client(
            timeout=httpx.Timeout(max(timeout_seconds, 20.0))
        )
    return _SHARED_TTS_CLIENT


class GeminiAPIError(RuntimeError):
    """خطای شفاف در فراخوانی Gemini API (بدون جعل پاسخ و بدون افشای کلید API)."""


class GeminiClient:
    """کلاینت سبک HTTP برای Gemini Interactions API با هدر x-goog-api-key."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        fallback_models: list[str] | None = None,
        interactions_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.api_key = (
            api_key if api_key is not None else settings.gemini_api_key
        ).strip()
        self.model = (model if model is not None else settings.gemini_model).strip()
        raw_fallbacks = (
            fallback_models
            if fallback_models is not None
            else settings.gemini_fallback_models
        )
        self.fallback_models = [m.strip() for m in raw_fallbacks if m and m.strip()]
        self.interactions_url = (
            interactions_url
            if interactions_url is not None
            else settings.gemini_interactions_url
        ).strip()
        self.tts_model = settings.gemini_tts_model
        self.tts_fallback_models = list(settings.gemini_tts_fallback_models)
        self.tts_voice = settings.gemini_tts_voice
        self.tts_base_url = settings.gemini_tts_base_url
        self.timeout_seconds = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else settings.gemini_timeout_seconds
        )
        self.last_model_used: str | None = None
        self.last_error: str | None = None

    def _model_candidates(self) -> list[str]:
        candidates = [self.model, *self.fallback_models]
        seen: set[str] = set()
        ordered: list[str] = []
        for name in candidates:
            if name and name not in seen:
                seen.add(name)
                ordered.append(name)
        return ordered

    def _sanitize_error(self, text: str) -> str:
        """از افشای اتفاقی کلید API در پیام‌های خطا جلوگیری می‌کند."""
        if self.api_key and self.api_key in text:
            text = text.replace(self.api_key, "[REDACTED]")
        return text[:400]

    @staticmethod
    def _extract_text(data: dict[str, Any]) -> str:
        """استخراج تمام بخش‌های متنی از stepهای دارای type == 'model_output'."""
        parts: list[str] = []
        steps = data.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, dict) or step.get("type") != "model_output":
                    continue
                content = step.get("content")
                if isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get("type") == "text":
                            text = item.get("text")
                            if isinstance(text, str) and text:
                                parts.append(text)
                elif isinstance(content, str) and content:
                    parts.append(content)

        combined = "\n".join(parts).strip()
        if not combined:
            raise GeminiAPIError(
                "پاسخ Gemini فاقد بخش متنی در steps با نوع model_output است."
            )
        return combined

    @staticmethod
    def _parse_retry_delay(response: httpx.Response) -> float:
        """استخراج زمان انتظار 429 از هدر Retry-After یا متن پاسخ (محدود به حداکثر ۶۵ ثانیه)."""
        header_val = response.headers.get("Retry-After")
        if header_val:
            try:
                seconds = float(header_val.strip())
                if seconds > 0:
                    return min(_MAX_RETRY_WAIT_SECONDS, max(1.0, math.ceil(seconds)))
            except ValueError:
                pass

        match = _RETRY_IN_RE.search(response.text or "")
        if match:
            try:
                seconds = float(match.group(1))
                if seconds > 0:
                    # +1 ثانیه حاشیه امن تا پنجره rate limit کامل باز شده باشد.
                    return min(_MAX_RETRY_WAIT_SECONDS, max(1.0, math.ceil(seconds) + 1.0))
            except ValueError:
                pass

        return _DEFAULT_429_WAIT_SECONDS

    def _call_interactions(self, model_input: Any) -> str:
        if not self.api_key:
            raise GeminiAPIError(
                "متغیر GEMINI_API_KEY تنظیم نشده است. لطفاً کلید را در فایل HW3/.env قرار دهید."
            )

        candidates = self._model_candidates()
        if not candidates:
            raise GeminiAPIError("هیچ مدل Gemini برای فراخوانی پیکربندی نشده است.")

        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        # در صورت خطای 429 (مثلاً Free Tier 5 RPM) تا ۲ دور کامل دیگر با انتظار مناسب تلاش می‌کنیم.
        max_rounds = 1 + _MAX_RATE_LIMIT_RETRY_ROUNDS
        errors: list[str] = []

        with httpx.Client(timeout=httpx.Timeout(self.timeout_seconds)) as client:
            for round_idx in range(max_rounds):
                saw_429 = False
                round_retry_wait = 0.0
                attempt_plan = (
                    candidates
                    if len(candidates) > 1
                    else [candidates[0], candidates[0]]
                )

                for idx, model_name in enumerate(attempt_plan):
                    payload = {"model": model_name, "input": model_input}
                    try:
                        response = client.post(
                            self.interactions_url, headers=headers, json=payload
                        )
                    except (httpx.TimeoutException, httpx.TransportError) as exc:
                        msg = (
                            f"round {round_idx + 1} / {model_name}: "
                            f"خطای شبکه/timeout ({self._sanitize_error(str(exc))})"
                        )
                        errors.append(msg)
                        self.last_error = msg
                        if idx < len(attempt_plan) - 1:
                            time.sleep(0.5 * (idx + 1))
                            continue
                        break

                    if response.status_code == 200:
                        try:
                            data = response.json()
                        except ValueError as exc:
                            raise GeminiAPIError(
                                f"{model_name}: پاسخ JSON معتبر برنگرداند ({exc})."
                            ) from exc
                        text = self._extract_text(data)
                        self.last_model_used = data.get("model") or model_name
                        self.last_error = None
                        return text

                    err_body = self._sanitize_error(response.text)
                    msg = (
                        f"round {round_idx + 1} / {model_name}: "
                        f"HTTP {response.status_code} - {err_body}"
                    )
                    errors.append(msg)
                    self.last_error = msg

                    if response.status_code == 429:
                        is_daily_quota = bool(_DAILY_QUOTA_RE.search(response.text or ""))
                        if not is_daily_quota:
                            saw_429 = True
                            round_retry_wait = max(
                                round_retry_wait, self._parse_retry_delay(response)
                            )

                    if (
                        response.status_code in _RETRYABLE_STATUS_CODES
                        and idx < len(attempt_plan) - 1
                    ):
                        # اگر همه مدل‌ها هنوز امتحان نشده‌اند سریع روی مدل fallback می‌رویم؛
                        # انتظار طولانی 429 فقط بعد از شکست کل مدل‌ها انجام می‌شود.
                        if response.status_code != 429 or len(candidates) > 1:
                            time.sleep(0.5 * (idx + 1))
                            continue
                        break

                    # خطاهای غیرقابل retry مثل 400/401/403 را فوراً و شفاف گزارش می‌کنیم.
                    if response.status_code not in _RETRYABLE_STATUS_CODES:
                        raise GeminiAPIError(f"خطای غیرقابل بازیابی از Gemini: {msg}")

                if saw_429 and round_idx < max_rounds - 1:
                    wait_seconds = min(
                        _MAX_RETRY_WAIT_SECONDS,
                        round_retry_wait or _DEFAULT_429_WAIT_SECONDS,
                    )
                    logger.warning(
                        "محدودیت نرخ (429) در Gemini؛ انتظار %.0f ثانیه پیش از دور %d از %d.",
                        wait_seconds,
                        round_idx + 2,
                        max_rounds,
                    )
                    time.sleep(wait_seconds)
                    continue
                break

        raise GeminiAPIError(
            "همه مدل‌های Gemini در دسترس نبودند یا خطا دادند: " + " | ".join(errors)
        )

    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
        json_mode: bool = False,
    ) -> str:
        """تولید متن از طریق Gemini Interactions API با الحاق تمیز system_instruction."""
        sections: list[str] = []
        if system_instruction and system_instruction.strip():
            sections.append(f"[SYSTEM INSTRUCTION]\n{system_instruction.strip()}")
        if json_mode:
            sections.append(
                "[OUTPUT FORMAT]\nفقط یک JSON معتبر برگردان. بدون متن اضافه و بدون توضیح بیرون از JSON."
            )
        sections.append(prompt.strip())
        full_input = "\n\n".join(sections)
        return self._call_interactions(full_input)

    def transcribe_audio(
        self, audio_bytes: bytes, mime_type: str = "audio/webm"
    ) -> str:
        """تبدیل صوت به متن از طریق ارسال inline base64 به Gemini Interactions API."""
        if not audio_bytes:
            raise GeminiAPIError("فایل صوتی خالی است.")

        clean_mime = (mime_type or "audio/webm").split(";", 1)[0].strip().lower()
        # MediaRecorder برخی مرورگرها خروجی صدا را با برچسب video/webm ارسال می‌کند.
        if clean_mime == "video/webm":
            clean_mime = "audio/webm"
        if not clean_mime.startswith("audio/"):
            raise GeminiAPIError(
                f"فرمت صوتی پشتیبانی نمی‌شود: {clean_mime}. لطفاً فایل صوتی معتبر (webm/wav/mp3/ogg) ارسال کنید."
            )

        encoded = base64.b64encode(audio_bytes).decode("ascii")
        model_input = [
            {
                "type": "text",
                "text": (
                    "این فایل صوتی را دقیقاً به همان زبانی که صحبت شده "
                    "(فارسی، انگلیسی یا ترکیبی) تبدیل به متن کن. "
                    "فقط متن ترنسکریپت را برگردان و چیزی حدس نزن یا اضافه نکن."
                ),
            },
            {
                "type": "audio",
                "data": encoded,
                "mime_type": clean_mime,
            },
        ]
        try:
            return self._call_interactions(model_input)
        except GeminiAPIError as exc:
            if "HTTP 400" in str(exc) or "unsupported" in str(exc).lower():
                raise GeminiAPIError(
                    f"پشتیبانی فرمت صوتی ({clean_mime}) در Gemini Interactions API رد شد: {exc}"
                ) from exc
            raise

    @staticmethod
    def _wrap_pcm_as_wav(pcm_bytes: bytes, mime_type: str) -> bytes:
        """تبدیل صوت خام PCM (در صورت برگشت audio/L16) به WAV قابل پخش در تگ <audio>."""
        rate_match = re.search(r"rate=(\d+)", mime_type, flags=re.IGNORECASE)
        sample_rate = int(rate_match.group(1)) if rate_match else 24000
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm_bytes)
        return buf.getvalue()

    def synthesize_speech(
        self,
        text: str,
        model: str | None = None,
        voice_name: str | None = None,
    ) -> tuple[bytes, str]:
        """تولید صوت فارسی/انگلیسی با Gemini generateContent TTS (خروجی audio/wav)."""
        if not self.api_key:
            raise GeminiAPIError(
                "متغیر GEMINI_API_KEY تنظیم نشده است. لطفاً کلید را در فایل HW3/.env قرار دهید."
            )

        clean_text = (text or "").strip()
        if not clean_text:
            raise GeminiAPIError("متن ورودی برای تبدیل به صوت خالی است.")
        if len(clean_text) > 600:
            clean_text = clean_text[:600]

        primary_tts = (model or self.tts_model).strip()
        tts_candidates: list[str] = []
        for candidate in [primary_tts, *self.tts_fallback_models]:
            if candidate and candidate not in tts_candidates:
                tts_candidates.append(candidate)

        effective_voice = (voice_name or self.tts_voice or "Kore").strip()
        gen_config: dict[str, Any] = {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": effective_voice}
                }
            },
        }

        payload = {
            "contents": [{"parts": [{"text": clean_text}]}],
            "generationConfig": gen_config,
        }
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        http_client = _get_tts_http_client(self.timeout_seconds)
        errors: list[str] = []
        response: httpx.Response | None = None
        used_model = primary_tts

        for tts_model in tts_candidates:
            url = f"{self.tts_base_url}/{tts_model}:generateContent"
            try:
                resp = http_client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                errors.append(f"{tts_model}: timeout/network ({self._sanitize_error(str(exc))})")
                continue

            if resp.status_code == 200:
                response = resp
                used_model = tts_model
                break

            err_short = self._sanitize_error(resp.text)
            errors.append(f"{tts_model}: HTTP {resp.status_code} - {err_short}")
            if resp.status_code in _RETRYABLE_STATUS_CODES:
                continue
            raise GeminiAPIError(
                f"خطای غیرقابل بازیابی در Gemini TTS ({tts_model}): HTTP {resp.status_code} - {err_short}"
            )

        if response is None:
            all_429 = errors and all("HTTP 429" in e for e in errors)
            if all_429:
                raise GeminiAPIError(
                    "سهمیه رایگان همه مدل‌های Gemini TTS موقتاً پر شده است (HTTP 429). مکالمه متنی بدون مشکل ادامه دارد."
                )
            raise GeminiAPIError(
                "همه مدل‌های Gemini TTS خطا دادند: " + " | ".join(errors)
            )

        tts_model = used_model

        try:
            data = response.json()
            candidates = data.get("candidates") or []
            parts = candidates[0]["content"]["parts"]
            inline = next(p["inlineData"] for p in parts if isinstance(p, dict) and "inlineData" in p)
            raw_b64 = inline["data"]
            mime_type = str(inline.get("mimeType") or "audio/wav").strip()
            audio_bytes = base64.b64decode(raw_b64)
        except (ValueError, KeyError, IndexError, StopIteration, TypeError) as exc:
            raise GeminiAPIError(f"ساختار پاسخ صوتی Gemini TTS نامعتبر است: {exc}") from exc

        if not audio_bytes:
            raise GeminiAPIError("پاسخ صوتی Gemini TTS خالی است.")

        lower_mime = mime_type.lower()
        if lower_mime.startswith("audio/l16") or lower_mime.startswith("audio/pcm"):
            audio_bytes = self._wrap_pcm_as_wav(audio_bytes, mime_type)
            mime_type = "audio/wav"

        self.last_model_used = tts_model
        self.last_error = None
        return audio_bytes, mime_type
