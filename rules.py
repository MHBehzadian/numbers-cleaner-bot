"""خواندن متن پیام‌های کانال و تشخیص مرتبط/نامرتبط با کلمات کلیدی (بدون هوش مصنوعی)."""

from __future__ import annotations

import re

# ----------------------------------------------------------------------------
# نرمال‌سازی
# ----------------------------------------------------------------------------
FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize(text: str) -> str:
    text = (text or "").translate(FA_DIGITS)
    for a, b in (("ي", "ی"), ("ك", "ک"), ("ۀ", "ه"), ("ة", "ه"), ("آ", "ا"), ("أ", "ا"),
                 ("\u200c", " "), ("\u200f", ""), ("\u200e", "")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip().lower()


# ----------------------------------------------------------------------------
# کلمات کلیدی پیش‌فرض (از داخل ربات هم قابل اضافه/حذف هستند)
# ----------------------------------------------------------------------------
DEFAULT_KEEP = [
    # موبایل
    "موبایل", "موبابل", "مبایل", "گوشی", "تلفن همراه", "سیم کارت", "سیمکارت",
    "شارژر", "قاب گوشی", "گلس", "هندزفری", "هدفون", "پاوربانک", "لوازم جانبی", "جانبی",
    "آیفون", "اپل", "سامسونگ", "شیائومی", "شیاومی", "هواوی", "نوکیا", "ریلمی", "اوپو",
    # لپ تاپ و کامپیوتر
    "لپ تاپ", "لپتاپ", "لب تاپ", "نوت بوک", "کامپیوتر", "رایانه", "تبلت", "مانیتور",
    "پرینتر", "چاپگر", "سخت افزار", "نرم افزار", "کافی نت", "کافینت", "گیم نت", "گیمنت",
    "شبکه", "آی تی",
    # دیجیتال
    "دیجیتال", "الکترونیک", "گجت", "ساعت هوشمند", "کنسول", "پلی استیشن",
    # تعمیرات
    "تعمیرات موبایل", "تعمیر موبایل", "تعمیرات گوشی", "تعمیر گوشی", "تعمیرات لپ تاپ",
    "تعمیر لپ تاپ", "تعمیرات کامپیوتر", "ال سی دی",
    # انگلیسی
    "mobile", "phone", "iphone", "apple", "samsung", "xiaomi", "huawei", "laptop",
    "notebook", "computer", "pc", "tablet", "digital", "gsm", "game net", "cafe net",
]

DEFAULT_REMOVE = [
    # خوراکی
    "سوپر", "هایپر", "گوشت", "مرغ", "ماهی", "پروتئین", "لبنیات", "نانوایی", "قنادی",
    "شیرینی", "آجیل", "خشکبار", "میوه", "تره بار", "سبزی", "رستوران", "فست فود", "کافه",
    "کافی شاپ", "پیتزا", "ساندویچ", "کبابی", "جگرکی", "غذا", "بستنی", "آبمیوه", "عطاری",
    "قصابی",
    # پوشاک و زیبایی
    "پوشاک", "لباس", "کفش", "مانتو", "بوتیک", "خیاطی", "پارچه", "طلا", "جواهر",
    "بدلیجات", "آرایشی", "بهداشتی", "آرایشگاه", "سالن زیبایی", "پیرایش", "عطر", "ادکلن",
    # خانه و ساختمان
    "ظروف", "یکبار مصرف", "یکبارمصرف", "پلاستیک", "مبل", "فرش", "پرده", "کابینت",
    "آهن", "مصالح", "ساختمانی", "شیرآلات", "کاشی", "سرامیک", "رنگ", "یراق", "شیشه",
    "آلومینیوم", "تاسیسات", "لوله", "املاک", "بنگاه",
    # خودرو
    "خودرو", "اتومبیل", "لاستیک", "تعویض روغن", "مکانیک", "صافکاری", "باطری سازی",
    "لنت", "یدکی", "موتورسیکلت", "موتور سیکلت", "کارواش", "تاکسی", "آژانس", "باربری",
    # خدمات و سایر
    "دندانپزشکی", "پزشک", "داروخانه", "مطب", "کلینیک", "آزمایشگاه", "دامپزشکی",
    "مدرسه", "آموزشگاه", "مهد کودک", "باشگاه", "تالار", "هتل", "بیمه", "کتاب",
    "لوازم التحریر", "اسباب بازی", "گلفروشی", "نجاری", "جوشکاری", "خشکشویی",
    "کلید سازی", "لوازم خانگی", "پت شاپ", "کشاورزی",
]


def _has(word: str, text_norm: str, text_sq: str) -> bool:
    w = normalize(word)
    if re.fullmatch(r"[a-z ]+", w):  # انگلیسی: کلمه کامل
        return re.search(r"\b" + re.escape(w) + r"\b", text_norm) is not None
    if len(w.replace(" ", "")) <= 3:  # کلمه کوتاه فارسی: کلمه کامل (نان، طلا، مرغ...)
        return re.search(r"(?:^|\s)" + re.escape(w) + r"(?:\s|$)", text_norm) is not None
    return w.replace(" ", "") in text_sq  # بقیه: بدون حساسیت به فاصله (لپ تاپ = لپتاپ)


def classify(name: str, keep_words, remove_words):
    """('keep' | 'remove' | 'unsure', دلیل)"""
    n = normalize(name)
    sq = n.replace(" ", "")
    pos = [w for w in keep_words if _has(w, n, sq)]
    neg = [w for w in remove_words if _has(w, n, sq)]
    if pos and not neg:
        return "keep", "+ " + "، ".join(pos[:3])
    if neg and not pos:
        return "remove", "− " + "، ".join(neg[:3])
    if pos and neg:
        return "unsure", f"+ {pos[0]} / − {neg[0]}"
    return "unsure", "کلمه‌ای پیدا نشد"


# ----------------------------------------------------------------------------
# استخراج اسم و شماره از متن پیام
# ----------------------------------------------------------------------------
PHONE_RE = re.compile(r"(?:\+?98|0098|0)?9\d{9}")
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d\u2190-\u21FF\u2B00-\u2BFF]+")
NOISE_RE = re.compile(r"^(task\b.*|database|finder|\d+)$", re.I)


def clean_phone(raw: str) -> str:
    d = re.sub(r"\D", "", raw.translate(FA_DIGITS))
    for p in ("0098", "98", "0"):
        if d.startswith(p) and len(d) - len(p) == 10:
            d = d[len(p):]
            break
    return "+98" + d if len(d) == 10 and d.startswith("9") else ""


def find_phone(text: str) -> str:
    t = re.sub(r"(?<=\d)[\s\-](?=\d)", "", (text or "").translate(FA_DIGITS))
    for m in PHONE_RE.findall(t):
        p = clean_phone(m)
        if p:
            return p
    return ""


def parse_post(text: str):
    """متن یک پست کانال -> (اسم، شهر، شماره) یا None اگر شماره نداشت."""
    phone = find_phone(text)
    if not phone:
        return None
    lines = []
    for ln in (text or "").splitlines():
        s = EMOJI_RE.sub("", ln).strip(" -–—|:")
        if not s or NOISE_RE.match(s):
            continue
        if find_phone(s) and len(re.sub(r"[\d+\s\-()]", "", s)) < 3:
            continue  # خطی که فقط شماره است
        lines.append(s)
    dash = [s for s in lines if "—" in s or " - " in s or "–" in s]
    pick = dash[0] if dash else (lines[0] if lines else "")
    parts = re.split(r"\s+[—–-]\s+", pick)
    if len(parts) >= 2:
        name, city = " — ".join(parts[:-1]).strip(), parts[-1].strip()
    else:
        name, city = pick.strip(), ""
    return name, city, phone
