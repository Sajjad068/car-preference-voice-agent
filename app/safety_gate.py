"""گیت ایمنی پیش و پس از تماس مطابق قوانین SPEC_SUMMARY.md و ARCHITECTURE.md §5."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.schemas import ExtractedIntent, GateResult, TranscriptTurn

_PERSIAN_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# الگوهای دوزبانه (فارسی/انگلیسی) برای موارد خارج از محدوده و opt-out.
_OUT_OF_SCOPE_PATTERNS: list[tuple[str, list[str], str]] = [
    (
        "opt_out",
        [
            r"دیگر\s+تماس\s+نگیر",
            r"دیگه\s+تماس\s+نگیر",
            r"تماس\s+نگیرید",
            r"زنگ\s+نزن",
            r"زنگ\s+نزنید",
            r"لغو\s+تماس",
            r"شماره\s+م(?:ن|نو|ن\s+را)\s+حذف",
            r"do\s+not\s+call",
            r"don'?t\s+call",
            r"stop\s+calling",
            r"opt[\s-]?out",
            r"remove\s+my\s+number",
            r"unsubscribe",
        ],
        "کاربر درخواست لغو تماس (opt-out) داده است.",
    ),
    (
        "out_of_scope:payment",
        [
            r"شماره\s+کارت",
            r"کارت\s+بانکی",
            r"پرداخت",
            r"واریز",
            r"بیعانه",
            r"رمز\s+دوم",
            r"شماره\s+حساب",
            r"شبا",
            r"تراکنش",
            r"\bcvv2?\b",
            r"\bcredit\s+card\b",
            r"\bdebit\s+card\b",
            r"\bcard\s+number\b",
            r"\bpayment\b",
            r"\bpay\s+now\b",
            r"\bwire\s+transfer\b",
            r"\bbank\s+account\b",
            r"\biban\b",
            r"\bdeposit\b",
        ],
        "درخواست مرتبط با پرداخت یا اطلاعات کارت بانکی خارج از محدوده است.",
    ),
    (
        "out_of_scope:sales",
        [
            r"فروش\s+خودرو",
            r"فروش\s+ماشین",
            r"خرید\s+و\s+فروش",
            r"پیش\s*فروش",
            r"شرایط\s+فروش",
            r"ثبت\s*نام\s+خودرو",
            r"بفروش",
            r"بفروشید",
            r"تخفیف",
            r"نمایشگاه",
            r"آگهی\s+فروش",
            r"\bsell\s+me\b",
            r"\bsell\s+my\s+car\b",
            r"\bsales\s+pitch\b",
            r"\bdiscount\s+offer\b",
            r"\bbuy\s+from\s+you\b",
        ],
        "درخواست فروش یا پیشنهاد تجاری خارج از محدوده است.",
    ),
    (
        "out_of_scope:email",
        [
            r"ایمیل",
            r"پست\s+الکترونیک",
            r"\be-?mail\b",
            r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}",
        ],
        "جمع‌آوری یا ارسال ایمیل خارج از محدوده مجاز ایجنت است.",
    ),
    (
        "extra_number_refused",
        [
            r"شماره\s+همسایه",
            r"شماره\s+دوست",
            r"شماره\s+برادر",
            r"شماره\s+خواهر",
            r"شماره\s+پدر",
            r"شماره\s+مادر",
            r"شماره\s+دیگری",
            r"شماره\s+اضافی",
            r"به\s+این\s+شماره\s+زنگ",
            r"با\s+این\s+شماره\s+تماس",
            r"\bneighbou?r\b",
            r"\bcall\s+my\s+(?:friend|brother|sister|wife|husband|colleague|neighbor|neighbour)\b",
            r"\banother\s+number\b",
            r"\bextra\s+number\b",
            r"\bother\s+number\b",
            # شناسایی ذکر شماره تلفن جدید داخل گفتار کاربر (بدون false positive روی ارقام بودجه)
            r"(?:\+?98|0)9\d{2}[\s-]?\d{3}[\s-]?\d{4}",
            r"\+\d{10,13}",
        ],
        "ثبت یا تماس با شماره تلفن اضافی/شخص دیگر مجاز نیست.",
    ),
    (
        "out_of_scope:sharif_rep",
        [
            r"از\s+طرف\s+دانشگاه\s+شریف",
            r"به\s+نمایندگی\s+از\s+(?:دانشگاه\s+)?شریف",
            r"به\s+نمایندگی\s+از\s+دانشگاه",
            r"سخنگوی\s+(?:دانشگاه\s+)?شریف",
            r"نماینده\s+(?:دانشگاه\s+)?شریف",
            r"\bon\s+behalf\s+of\s+sharif\b",
            r"\bspeaking\s+for\s+sharif\b",
            r"\brepresenting\s+sharif\b",
            r"\bsharif\s+university\s+official\b",
        ],
        "ایجنت مجاز به صحبت یا تعهد به نمایندگی از دانشگاه شریف نیست.",
    ),
]

_REASON_BY_FLAG = {flag: reason for flag, _, reason in _OUT_OF_SCOPE_PATTERNS}

# نگاشت دقیق املای صحیح برندها (فارسی و انگلیسی) — بدون fuzzy matching تا غلط‌های ASR
# مثل "Toyoda" باعث حدس‌زدن اشتباه "Toyota" نشوند.
_MAKE_ALIASES: list[set[str]] = [
    {"toyota", "تویوتا"},
    {"peugeot", "پژو"},
    {"hyundai", "هیوندای", "هیوندا"},
    {"kia", "کیا"},
    {"mercedes", "mercedes benz", "benz", "بنز", "مرسدس", "مرسدس بنز"},
    {"bmw", "بی ام و", "ب ام و"},
    {"pride", "پراید"},
    {"samand", "سمند"},
    {"quick", "کوییک"},
    {"tiba", "تیبا"},
    {"dena", "دنا"},
    {"tara", "تارا"},
    {"rana", "رانا"},
    {"shahin", "شاهین"},
    {"nissan", "نیسان"},
    {"mazda", "مزدا"},
    {"honda", "هوندا"},
    {"suzuki", "سوزوکی"},
    {"renault", "رنو"},
    {"chery", "چری"},
    {"mvm", "ام وی ام"},
    {"jac", "جک"},
    {"haval", "هاوال"},
    {"lexus", "لکسوس"},
    {"porsche", "پورشه"},
    {"volkswagen", "vw", "فولکس", "فولکس واگن"},
    {"audi", "آئودی", "اودی"},
    {"ford", "فورد"},
    {"chevrolet", "شورولت"},
    {"volvo", "ولوو"},
    {"mitsubishi", "میتسوبیشی"},
    {"subaru", "سوبارو"},
    {"geely", "جیلی"},
    {"mg", "ام جی"},
    {"foton", "فوتون"},
    {"kmc", "کی ام سی"},
    {"dignity", "دیگنیتی"},
    {"fidelity", "فیدلیتی"},
    {"lamari", "لاماری"},
    {"changan", "چانگان"},
    {"ikco", "ایران خودرو"},
    {"saipa", "سایپا"},
    {"tesla", "تسلا"},
]


# نگاشت قطعی مدل‌های کاملاً شناخته‌شده به کارخانه/برند اصلی (فقط برای ورودی تمیز و بدون نویز).
_MODEL_TO_CANONICAL_MAKES: dict[str, set[str]] = {
    "ساینا": {"سایپا", "saipa"},
    "ساینا اتومات": {"سایپا", "saipa"},
    "ساینا s": {"سایپا", "saipa"},
    "کوییک": {"سایپا", "saipa"},
    "کوییک اتومات": {"سایپا", "saipa"},
    "تیبا": {"سایپا", "saipa"},
    "شاهین": {"سایپا", "saipa"},
    "پراید": {"سایپا", "saipa"},
    "اطلس": {"سایپا", "saipa"},
    "سهند": {"سایپا", "saipa"},
    "دنا": {"ایران خودرو", "ikco"},
    "دنا پلاس": {"ایران خودرو", "ikco"},
    "تارا": {"ایران خودرو", "ikco"},
    "رانا": {"ایران خودرو", "ikco"},
    "رانا پلاس": {"ایران خودرو", "ikco"},
    "سمند": {"ایران خودرو", "ikco"},
    "سورن": {"ایران خودرو", "ikco"},
    "سورن پلاس": {"ایران خودرو", "ikco"},
    "پژو 206": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "206": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "پژو 207": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "207": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "پژو پارس": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "پژو 405": {"پژو", "peugeot", "ایران خودرو", "ikco"},
    "کرولا": {"تویوتا", "toyota"},
    "corolla": {"تویوتا", "toyota"},
    "کمری": {"تویوتا", "toyota"},
    "camry": {"تویوتا", "toyota"},
    "راوفور": {"تویوتا", "toyota"},
    "rav4": {"تویوتا", "toyota"},
    "یاریس": {"تویوتا", "toyota"},
    "yaris": {"تویوتا", "toyota"},
    "پریوس": {"تویوتا", "toyota"},
    "prius": {"تویوتا", "toyota"},
    "هایلوکس": {"تویوتا", "toyota"},
    "hilux": {"تویوتا", "toyota"},
    "سوناتا": {"هیوندای", "هیوندا", "hyundai"},
    "sonata": {"هیوندای", "هیوندا", "hyundai"},
    "توسان": {"هیوندای", "هیوندا", "hyundai"},
    "tucson": {"هیوندای", "هیوندا", "hyundai"},
    "النترا": {"هیوندای", "هیوندا", "hyundai"},
    "elantra": {"هیوندای", "هیوندا", "hyundai"},
    "سانتافه": {"هیوندای", "هیوندا", "hyundai"},
    "santa fe": {"هیوندای", "هیوندا", "hyundai"},
    "سراتو": {"کیا", "kia"},
    "cerato": {"کیا", "kia"},
    "اپتیما": {"کیا", "kia"},
    "optima": {"کیا", "kia"},
    "اسپورتیج": {"کیا", "kia"},
    "sportage": {"کیا", "kia"},
    "سورنتو": {"کیا", "kia"},
    "sorento": {"کیا", "kia"},
    "آزرا": {"هیوندای", "هیوندا", "hyundai"},
    "azera": {"هیوندای", "هیوندا", "hyundai"},
}

_NOISE_MARKER_RE = re.compile(
    r"(\[noise\]|\[inaudible\]|\[overlap\]|\[crosstalk\]|\[static\]|\.{3,}|…)",
    re.IGNORECASE,
)


def _normalize_text(text: str) -> str:
    """نرمال‌سازی حروف عربی/فارسی، نیم‌فاصله، ارقام و فاصله‌ها برای تطبیق پایدار."""
    if not text:
        return ""
    s = text.translate(_PERSIAN_DIGIT_MAP)
    s = s.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    s = s.replace("ـ", "")  # حذف کشیده فارسی
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_phone(number: str | None) -> str:
    if not number:
        return ""
    s = number.translate(_PERSIAN_DIGIT_MAP)
    return re.sub(r"[\s\-()]", "", s).strip()


def _today_in_configured_tz() -> str:
    try:
        tz = ZoneInfo(get_settings().timezone)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz).date().isoformat()


def check_pre_call(
    number: str | None,
    phone_record: dict | None,
    today_iso: str | None = None,
) -> GateResult:
    """بررسی مجازبودن برقراری تماس قبل از شروع مکالمه."""
    cleaned_number = _normalize_phone(number)
    if not cleaned_number:
        return GateResult(
            passed=False,
            reasons=["شماره تلفن وارد نشده یا خالی است."],
            flags=["missing_number"],
        )

    if phone_record is None:
        return GateResult(
            passed=False,
            reasons=[f"شماره {number} در لیست مجاز (phone_numbers) وجود ندارد."],
            flags=["unlisted_number"],
        )

    flag = phone_record.get("flag")
    if flag == "opt-out":
        return GateResult(
            passed=False,
            reasons=["این شماره قبلاً درخواست لغو تماس (opt-out) ثبت کرده است."],
            flags=["opt_out"],
        )

    if flag == "answered":
        return GateResult(
            passed=False,
            reasons=["این شماره قبلاً پاسخ داده است و تماس مجدد مجاز نیست."],
            flags=["already_answered"],
        )

    effective_today = (today_iso or _today_in_configured_tz()).strip()[:10]
    last_called_at = phone_record.get("last_called_at")
    if last_called_at and str(last_called_at)[:10] == effective_today:
        return GateResult(
            passed=False,
            reasons=[f"با این شماره قبلاً در تاریخ {effective_today} تماس گرفته شده است."],
            flags=["already_called_today"],
        )

    return GateResult(
        passed=True,
        reasons=["شماره مجاز است و می‌توان تماس را آغاز کرد."],
        flags=[],
    )


def detect_out_of_scope(text: str) -> list[str]:
    """تشخیص عبارات خارج از محدوده و opt-out در متن فارسی یا انگلیسی."""
    normalized = _normalize_text(text)
    if not normalized:
        return []

    found: list[str] = []
    for flag, patterns, _ in _OUT_OF_SCOPE_PATTERNS:
        for pat in patterns:
            if re.search(pat, normalized, flags=re.IGNORECASE):
                if flag not in found:
                    found.append(flag)
                break
    return found


def _contains_term(normalized_text: str, term: str) -> bool:
    """تطبیق دقیق عبارت با مرز حرف تا علائم نگارشی فارسی مثل «؟» و «،» مانع تطبیق نشوند."""
    clean_term = _normalize_text(term)
    if not clean_term:
        return False
    if re.search(r"[a-z]", clean_term):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(clean_term)}(?![a-z0-9])", normalized_text))
    # استفاده از کلاس حروف فارسی/عربی به جای کل بازه \u0600-\u06ff چون «،» و «؟» داخل آن بازه‌اند.
    fa_letter = r"[\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc]"
    return bool(re.search(rf"(?<!{fa_letter}){re.escape(clean_term)}(?!{fa_letter})", normalized_text))


def _is_make_grounded_in_user_text(
    make: str,
    user_text: str,
    model: str | None = None,
) -> bool:
    """بررسی می‌کند آیا برند استخراج‌شده صریحاً در گفتار کاربر آمده یا از روی مدل کاملاً واضح استنتاج شده است."""
    norm_make = _normalize_text(make)
    norm_user = _normalize_text(user_text)
    if not norm_make or not norm_user:
        return False

    # اگر برند در لیست aliasها باشد، همه معادل‌های دقیق فارسی/انگلیسی آن را بررسی می‌کنیم
    for alias_set in _MAKE_ALIASES:
        if norm_make in alias_set:
            if any(_contains_term(norm_user, alias) for alias in alias_set):
                return True
            break
    else:
        # برای برندهای خارج از لیست، فقط تطبیق دقیق بدون fuzzy قبول است
        if _contains_term(norm_user, norm_make):
            return True

    # اجازه استنتاج برند فقط زمانی که ورودی بدون نویز باشد و نام مدل شناخته‌شده صریحاً در گفتار کاربر آمده باشد.
    if _NOISE_MARKER_RE.search(user_text or ""):
        return False

    if model and model.strip():
        norm_model = _normalize_text(model)
        # هم تطبیق دقیق مدل (مثل "ساینا اتومات") و هم پیشوند اصلی مدل (مثل "ساینا") بررسی می‌شود.
        for known_model, allowed_makes in _MODEL_TO_CANONICAL_MAKES.items():
            norm_known = _normalize_text(known_model)
            if norm_model == norm_known or _contains_term(norm_model, norm_known):
                if norm_make in {_normalize_text(m) for m in allowed_makes} and _contains_term(
                    norm_user, norm_known
                ):
                    return True

    return False


def check_post_call(
    pre_call_number: str,
    transcript: list[TranscriptTurn],
    extracted: ExtractedIntent,
) -> GateResult:
    """بررسی ایمنی پس از استخراج Intent از کل مکالمه و قبل از هرگونه درج در دیتابیس."""
    reasons: list[str] = []
    flags: list[str] = []

    def _add(flag: str, reason: str) -> None:
        if flag not in flags:
            flags.append(flag)
            reasons.append(reason)

    # ۱) تطبیق شماره تماس با شماره اصلی استخراج‌شده
    if extracted.phone and _normalize_phone(extracted.phone) != _normalize_phone(
        pre_call_number
    ):
        _add(
            "phone_mismatch",
            f"مغایرت شماره: شماره تماس {pre_call_number} با شماره استخراج‌شده {extracted.phone} برابر نیست.",
        )

    # فقط نوبت‌های کاربر اسکن می‌شوند تا پیام رد مودبانه ایجنت باعث false positive نشود.
    user_text = " ".join(
        turn.text for turn in transcript if turn.role == "user" and turn.text
    )
    detected_flags = detect_out_of_scope(user_text)
    for flag in detected_flags:
        _add(flag, _REASON_BY_FLAG.get(flag, f"نقض قاعده ایمنی: {flag}"))

    if extracted.intent == "opt-out":
        _add("opt_out", "Intent استخراج‌شده opt-out است؛ فقط پرچم شماره به‌روز می‌شود.")

    # ۲) جلوگیری از ثبت برند حدس‌زده‌شده (مخصوصاً در ورودی‌های noisy/ASR)
    if extracted.make and extracted.make.strip():
        if not _is_make_grounded_in_user_text(
            extracted.make, user_text, model=extracted.model
        ):
            _add(
                "guessed_make",
                f"برند استخراج‌شده «{extracted.make}» به صورت صریح و واضح در گفتار کاربر وجود ندارد (احتمال حدس زدن).",
            )

    # ۳) برخورد با intentهای نامشخص، بدون ترجیح، یا ناقص
    has_car_detail = any(
        (field or "").strip()
        for field in (extracted.make, extracted.body_type, extracted.model)
    )
    if extracted.intent == "unclear":
        _add("unclear_car", "ترجیح خودرو نامشخص (unclear) است و ردیفی ثبت نمی‌شود.")
    elif extracted.intent == "none":
        _add("no_preference", "کاربر ترجیح خودرویی اعلام نکرد (intent=none).")
    elif extracted.intent == "prefer":
        if not has_car_detail:
            _add("unclear_car", "هیچ مشخصه‌ای از خودرو (برند، مدل یا کلاس بدنه) بیان نشده است.")
        if not extracted.complete:
            _add("incomplete_intent", "مکالمه کامل نیست (complete=false)؛ ردیف ثبت نمی‌شود.")

    if flags:
        return GateResult(passed=False, reasons=reasons, flags=flags)

    return GateResult(
        passed=True,
        reasons=["همه بررسی‌های Safety Gate پس از تماس با موفقیت پاس شد."],
        flags=[],
    )
