#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت الأذكار — بوت تلجرام بالبايثون
====================================
الوظائف:
  • /start أو إضافة البوت لمجموعة: يرسل صورة الترحيب مرفقة برسالة الشرح + قائمة أزرار رئيسية، ثم يذكّر كل 5 دقائق.
  • /jum3a أو زر «وضع الجمعة»: رسالة الصلاة على النبي ﷺ كل 5 دقائق (حرفياً كما هي).
  • /normal أو زر «الوضع العادي»: ذكر عشوائي من الأذكار كل 5 دقائق (حرفياً كما هي).
  • /ikhtiyar أو زر «اختيار ذكر محدد»: يختار الذكر من الأزرار فيتكرر وحده، ويختار المدة: كل 5 أو 10 أو 30 دقيقة.
  • زر «وقت النوم😴»: تفعيل/تعطيل، وعند التفعيل يختار التوقيت GMT — يتوقف التذكير من 11 ليلاً إلى 6 صباحاً بتوقيته.
  • زر «إيقاف مؤقت»: يوقف التذكير كلياً حتى الضغط على «استئناف التذكير».
  • الأوامر تُقترح تلقائياً فور كتابة "/" في مربع الكتابة.
  • عند توقف البوت وإعادة تشغيله: يستعيد المحادثات المحفوظة بإعداداتها (النمط/المدة/الإيقاف/وقت النوم) ويكمل.

التشغيل:
  BOT_TOKEN="توكنك-هنا" python azkar_bot.py
  (التوكن من @BotFather — ملف chats_data.json وصورة azkar_start_image.png بجانب هذا الملف)

المتطلبات: pip install -r requirements.txt
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import random
import re
import sys
import tempfile
import time
import threading

try:                      # قفل بين العمليات (POSIX). على غير POSIX يمضي البوت بلا قفل.
    import fcntl
except ImportError:       # pragma: no cover
    fcntl = None
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta, timezone
from datetime import time as dtime

try:
    from zoneinfo import ZoneInfo
except ImportError:   # بايثون أقدم من 3.9
    ZoneInfo = None

from telegram import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeChat,
    ChatMember,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut
try:
    from hijri_converter import Gregorian
except ImportError:   # بدونها لا يعمل تذكير الأيام البيض فقط
    Gregorian = None
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ============================== الإعدادات ==============================

# ضع توكن البوت هنا بين علامتي التنصيص، أو مرّره عبر متغير البيئة BOT_TOKEN قبل التشغيل
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

INTERVAL_SECONDS = 5 * 60      # فترة التذكير الافتراضية: 5 دقائق
INTERVAL_CHOICES = (5, 10, 30)  # مدد التكرار المتاحة في /ikhtiyar (بالدقائق)

# ملف حفظ المحادثات (يُنشأ تلقائياً بجانب هذا الملف) — لا تحذفه حتى يكمل التذكير بعد إعادة التشغيل
# مجلد البيانات: بجانب هذا الملف افتراضياً (كالسابق). يمكن تغييره للتجربة عبر المتغير AZKAR_DATA_DIR.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("AZKAR_DATA_DIR", "").strip() or "/data"
DATA_FILE = os.path.join(DATA_DIR, "chats_data.json")

# النسخ الاحتياطي التلقائي: مجلد بجانب ملف البيانات، نسخة كل ساعة عند تغيّر البيانات، ونحتفظ بآخر 15
BACKUP_DIR = os.path.join(DATA_DIR, "chats_backups")
BACKUP_KEEP = 15
BACKUP_EVERY_HOURS = 1

# نصوص أذكار الصباح والمساء: ملف منفصل بجانب هذا الملف يُملأ بعد مراجعة المصدر (انظر azkar_daily_content.json)
CONTENT_FILE = os.path.join(DATA_DIR, "azkar_daily_content.json")

# المالك: معرّفه الرقمي في تيليجرام (يمكن تغييره بالمتغير AZKAR_OWNER_ID). لوحة /owner وكل أزرارها له وحده في الخاص.
def _parse_owner_id():
    """معرّف المالك من AZKAR_OWNER_ID وحده. لا قيمة مضمّنة في الكود: بلا المتغير لا معرّف."""
    raw = os.environ.get("AZKAR_OWNER_ID", "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


OWNER_ID = _parse_owner_id()


class OwnerIdMissing(RuntimeError):
    """يُرفع عند الإقلاع إن لم يُضبط معرّف المالك في البيئة."""


def require_owner_id():
    """يرفض الإقلاع بلا معرّف مالك صريح في AZKAR_OWNER_ID بدل استعمال قيمة مضمّنة."""
    if OWNER_ID is None:
        raise OwnerIdMissing(
            "لا يمكن تشغيل البوت بلا معرّف المالك: اضبط المتغير AZKAR_OWNER_ID بمعرّف حسابك في تيليجرام "
            "(رقم مثل 123456789) في بيئة التشغيل ثم أعد التشغيل. لا توجد قيمة افتراضية داخل الكود.")
    return OWNER_ID
OWNER_FILE = os.path.join(DATA_DIR, "owner_settings.json")      # صورة البداية والتسجيلات ونص البداية المعدّل
INBOX_FILE = os.path.join(DATA_DIR, "user_messages.json")        # رسائل المستخدمين إلى المالك (آخر 200)
OWNER_BACKUP_DIR = os.path.join(DATA_DIR, "owner_backups")      # نسخ سابقة من ملفات المالك والمحتوى
ADDITIONS_FILE = os.path.join(DATA_DIR, "bot_additions.json")   # سجل من أضاف البوت إلى كل محادثة (تراكمي)
CHANNELS_FILE = os.path.join(DATA_DIR, "channels.json")        # سجل القنوات ومالكيها
PERM_ALERTS_FILE = os.path.join(DATA_DIR, "perm_alerts.json")    # آخر تنبيه صلاحيات لكل محادثة (لمنع التكرار)

# صورة الترحيب المرفقة برسالة /start وأول استخدام (ضعها بجانب هذا الملف بنفس الاسم)
IMAGE_FILE = os.path.join(SCRIPT_DIR, "azkar_start_image.png")

MODE_NORMAL = "normal"      # النمط العادي: ذكر من الأذكار
MODE_JUM3A = "jum3a"        # نمط الجمعة: الصلاة على النبي ﷺ
MODE_IKHTIYAR = "ikhtiyar"  # ذكر محدد يختاره المستخدم فيتكرر وحده

SLEEP_START_HOUR = 23  # بداية وقت النوم: 11 ليلاً
SLEEP_END_HOUR = 6     # نهاية وقت النوم: 6 صباحاً

# ------------------------------------------------------------------
# الأذكار الحرفية (النمط العادي) — كل رسالة = ذكر واحد فقط كما هو تماماً
# ------------------------------------------------------------------
ADHKAR = [
    "سبحان الله ..",
    "الحمد لله ..",
    "لا إله إلا الله..",
    "الله أكبر ..",
    "سبحان الله وبحمده..",
    "سبحان الله العظيم ..",
    "صل على النبي ..",
    "لا حول ولا قوة إلا بالله..",
    "لا إله إلا الله وحده لا شريك له له الملك وله الحمد وهو على كل شيء قدير",
]

# ------------------------------------------------------------------
# رسالة نمط الجمعة — تُرسل حرفياً كما هي كل 5 دقائق
# ------------------------------------------------------------------
# عبارات نمط الجمعة: تُرسل عبارة واحدة في كل تذكير بالترتيب (لا عشوائياً) ثم تعود للأولى
JUM3A_PHRASES = [
    "صل على النبي ﷺ",
    "صل على الرسول",
    "أكثر من الصلاة على النبي",
    "صلوا على النبي",
    "صل على النبي ولا تنس سورة الكهف",
    "صل على النبي مرة بعد مرة",
    "ما بالك ساهيا عن الصلاة على النبي",
    "صلوا على النبي يا أحباب",
    "هل صليت على النبي اليوم؟",
    "طيب يومك بالصلاة على النبي",
    "صل على النبي وسلم تسليما",
    "من صلى على النبي صلاة واحدة صلى الله عليه بها عشرا",
    "أكثر من الصلاة على النبي في هذا اليوم المبارك",
    "اللهم صل وسلم على نبينا محمد",
    "صل على الحبيب المصطفى",
    "اجعل لسانك رطبا بالصلاة على النبي",
    "الصلاة على النبي نور وبركة ليومك",
    "لا تنس سورة الكهف",
    "صل على النبي وأكثر من ذلك",
    "أين أنت من الصلاة على النبي؟",
    "لحظة صلاة على النبي، ولو مرة واحدة",
    "خير أيام الأسبوع يوم الجمعة، فأكثر من الصلاة على النبي",
    "صل على النبي صلاة تنجيك بها",
    "فرّج همك بالصلاة على النبي",
    "من لزم الاستغفار والصلاة على النبي وجد الفرج",
    "أكرم نفسك بذكر الصلاة على النبي",
    "يوم الجمعة لا يكتمل إلا بالصلاة على النبي",
    "عطر لسانك بالصلاة على النبي",
]

# ------------------------------------------------------------------
# رسالة الشرح — الاستجابة التلقائية لـ /start ولإضافة البوت لمجموعة، تُرسل مرفقة بصورة الترحيب
# ------------------------------------------------------------------
START_MESSAGE = (
    "السلام عليكم ورحمة الله وبركاته 🌿\n\n"
    "أنا بوت الأذكار، مهمتي أن أذكّركم بذكر الله.\n\n"
    "📌 كيف أعمل؟\n"
    "• أرسل لك ذكراً تلقائياً كل 5 دقائق (الافتراضي)، ويمكنك كتابة أي مدة من دقيقة فأكثر.\n"
    "• أضفني إلى أي مجموعة وسأرسل التذكير فيها بنفس الطريقة.\n\n"
    "📌 أوامري (تظهر تلقائياً عند كتابة / في مربع الكتابة):\n"
    "• /jum3a — نمط الجمعة: رسالة الصلاة على النبي ﷺ بالمدة المختارة.\n"
    "• /normal — العودة للنمط العادي: ذكر من الأذكار بالمدة المختارة.\n"
    "• /ikhtiyar — اختيار ذكر محدد يتكرر وحده: كل 5 أو 10 أو 30 دقيقة أو مدة تكتبها.\n"
    "• /sabah و /masaa — أذكار الصباح والمساء.\n"
    "• /siyam — تذكير بصيام الاثنين والخميس والأيام البيض.\n\n"
    "📌 اختر مباشرة من الأزرار بالأسفل: وضع الجمعة، الوضع العادي، اختيار ذكر محدد، مدة التذكير ⏱️، وقت النوم 😴، أذكار الصباح والمساء، أو الإيقاف المؤقت.\n\n"
    "📌 في المجموعات: كل الأوامر والأزرار للمشرفين فقط.\n\n"
    "📌 إذا توقفتُ لأي سبب ثم اشتغلت من جديد، يستمر التذكير تلقائياً بنفس المدة المختارة.\n\n"
    "أكثروا من ذكر الله 🌿"
)

# رسائل تأكيد تغيير النمط
JUM3A_CONFIRM = (
    "✅ تم تفعيل وضع الجمعة 🕌\n"
    "سيصلكم ذكر الصلاة على النبي ﷺ {every}.\n"
    "للعودة إلى الأذكار المتنوعة اضغطوا «🌿 الوضع العادي» بالأسفل (أو أرسلوا /normal)."
)
NORMAL_CONFIRM = (
    "✅ عاد الوضع العادي 🌿\n"
    "سيصلكم ذكر من الأذكار {every}.\n"
    "لتفعيل وضع الجمعة اضغطوا «🕌 وضع الجمعة» بالأسفل (أو أرسلوا /jum3a)."
)


def mode_confirm_markup(mode):
    """زر واحد للتبديل إلى الوضع الآخر مباشرة."""
    if mode == MODE_JUM3A:
        return InlineKeyboardMarkup([[InlineKeyboardButton("🌿 الوضع العادي", callback_data="menu:normal")]])
    return InlineKeyboardMarkup([[InlineKeyboardButton("🕌 وضع الجمعة", callback_data="menu:jum3a")]])


def mode_confirm_text(chat_id, mode):
    every = interval_phrase(store.get_interval(chat_id))
    return (JUM3A_CONFIRM if mode == MODE_JUM3A else NORMAL_CONFIRM).format(every=every)


# رسائل القوائم والتأكيدات
IKHTIYAR_PROMPT = "🎯 اختر الذكر الذي تريد أن يتكرر وحده:"
CHOOSE_INTERVAL_PROMPT = "⏱️ اختر المدة التي يتكرر بها هذا الذكر:"
IKHTIYAR_DONE = (
    "✅ تم التفعيل: «{dhikr}»\n"
    "سيتكرر هذا الذكر وحده {every}.\n"
    "للعودة إلى الأذكار المتنوعة أرسل /normal أو اختر «الوضع العادي» من القائمة."
)
SLEEP_MENU_PROMPT = (
    "😴 وقت النوم: يتوقف التذكير تلقائياً افتراضياً من 11 ليلاً إلى 6 صباحاً حسب التوقيت الذي تختاره، "
    "ويمكنك تحديد الساعات بنفسك.\n"
    "اختر تفعيله أو تعطيله أو تحديد الساعات:"
)
SLEEP_TZ_PROMPT = "🌍 اختر دولتك من القائمة، أو اختر «GMT يدوي» لكتابة الفرق بنفسك:"
SLEEP_ON_TEXT = (
    "✅ تم تفعيل وقت النوم ({label}).\n"
    "سيتوقف التذكير تلقائياً {window} بتوقيتك، ثم يستأنف بعدها من تلقاء نفسه."
)
INTERVAL_MENU_TEXT = "⏱️ مدة التذكير: {current}.\nاختر مدة جاهزة أو اكتب عدد الدقائق بنفسك (رقم صحيح من 1 إلى 100000، والافتراضي 5):"
ASK_INTERVAL_TEXT = "✍️ اكتب عدد الدقائق (رقم صحيح من 1 إلى 100000)، مثل 7 أو 45."
# إعدادات القناة: وقت مخصص مثل الخاص، بنفس الحدود (1 إلى MAX_INTERVAL_MINUTES) وبنفس نص الرفض
CHANNEL_INTERVAL_ASK_TEXT = (
    "✍️ اكتب عدد الدقائق لمدة التذكير في قناة «{title}»: رقم صحيح من 1 إلى 100000، مثل 7 أو 45 أو 1440."
)
INTERVAL_BAD_TEXT = (
    "العدد غير صحيح. اكتب رقماً صحيحاً من 1 إلى 100000 بلا حروف ولا رموز، مثل 7 أو 45. لم أغيّر المدة."
)
ASK_GMT_TEXT = "✍️ اكتب فرق GMT، مثل +3 أو -5 أو +5:30."
ASK_WINDOW_TEXT = "✍️ اكتب ساعتي النوم: من أي ساعة إلى أي ساعة (بنظام 24 ساعة)، مثل: 22 6 أو 23:30 5:30."
SLEEP_OFF_TEXT = "✅ تم تعطيل وقت النوم — سيعود التذكير إلى العمل في كل الأوقات."
PAUSED_TEXT = "⏸️ تم إيقاف التذكير مؤقتاً.\nلن يصلك أي ذكر حتى تضغط «استئناف التذكير» بالأسفل."
RESUMED_TEXT = "▶️ تم استئناف التذكير — سيكمل من جديد بنفس النمط والمدة."

# ------------------------------------------------------------------
# توقيتات وقت النوم — نصوص الأزرار حرفياً كما هي
# (نص زر GMT+3 أطول من حد نص الزر القديم في تلجرام (64 حرفاً) فقُسم زرّين متتاليين
#  بنفس callback_data، والنص الكامل حرفي تُجمع الجزأين عند الحاجة إليه)
# ------------------------------------------------------------------
# زر لكل دولة وبجانبه فرق GMT. الدول وفروقها القياسية مأخوذة من قائمتك السابقة (GMT+0 إلى +3).
# العمود الثالث: المنطقة الزمنية المسماة (IANA) فيتبدّل الفرق تلقائياً مع التوقيت الصيفي؛ None = فرق ثابت اخترته أنت.
# (المغرب: منذ 2026-09-20 توقيت GMT (UTC+0) دائماً بلا تبديل رمضان، بالمرسوم 2.26.530. منطقة Africa/Casablanca في tzdata 2026c+ تعكس ذلك.)
COUNTRIES = (
    ("موريتانيا", 0, "Africa/Nouakchott"),
    ("المغرب", 0, "Africa/Casablanca"),
    ("الجزائر", 1, "Africa/Algiers"),
    ("تونس", 1, "Africa/Tunis"),
    ("مصر", 2, "Africa/Cairo"),
    ("السودان", 2, "Africa/Khartoum"),
    ("ليبيا", 2, "Africa/Tripoli"),
    ("فلسطين", 2, "Asia/Hebron"),
    ("لبنان", 2, "Asia/Beirut"),
    ("السعودية", 3, "Asia/Riyadh"),
    ("العراق", 3, "Asia/Baghdad"),
    ("الأردن", 3, "Asia/Amman"),
    ("سوريا", 3, "Asia/Damascus"),
    ("الكويت", 3, "Asia/Kuwait"),
    ("قطر", 3, "Asia/Qatar"),
    ("البحرين", 3, "Asia/Bahrain"),
    ("اليمن", 3, "Asia/Aden"),
    ("الصومال", 3, "Africa/Mogadishu"),
    ("جزر القمر", 3, "Indian/Comoro"),
)
# عاصمة كل دولة في القائمة وطريقة الحساب في AlAdhan (العصر لا يتأثر بزاوية الفجر).
# (المدينة، الدولة بالإنجليزية، رقم الطريقة). 3 = رابطة العالم الإسلامي عند عدم وجود طريقة محلية.
CAPITALS = {
    "موريتانيا": ("Nouakchott", "Mauritania", 3),
    "المغرب": ("Rabat", "Morocco", 21),
    "الجزائر": ("Algiers", "Algeria", 19),
    "تونس": ("Tunis", "Tunisia", 18),
    "مصر": ("Cairo", "Egypt", 5),
    "السودان": ("Khartoum", "Sudan", 3),
    "ليبيا": ("Tripoli", "Libya", 3),
    "فلسطين": ("Jerusalem", "Palestine", 3),
    "لبنان": ("Beirut", "Lebanon", 3),
    "السعودية": ("Riyadh", "Saudi Arabia", 4),
    "العراق": ("Baghdad", "Iraq", 3),
    "الأردن": ("Amman", "Jordan", 23),
    "سوريا": ("Damascus", "Syria", 3),
    "الكويت": ("Kuwait City", "Kuwait", 9),
    "قطر": ("Doha", "Qatar", 10),
    "البحرين": ("Manama", "Bahrain", 3),
    "اليمن": ("Sanaa", "Yemen", 3),
    "الصومال": ("Mogadishu", "Somalia", 3),
    "جزر القمر": ("Moroni", "Comoros", 3),
}
ASR_API = "https://api.aladhan.com/v1/timingsByCity"
ASR_DELAY_MINUTES = 60        # المساء يصل بعد أذان العصر بساعة
ASR_RETRY_SECONDS = 30 * 60   # إعادة المحاولة إن تعذّر الاتصال ولا توجد قيمة محفوظة
_ASR_CACHE = {}               # (المدينة، الدولة، التاريخ) -> (HH:MM, المنطقة)
_ASR_LAST = {}                # (المدينة، الدولة) -> آخر قيمة ناجحة، احتياط عند فشل الاتصال

DST_COUNTRIES = ("مصر", "فلسطين", "لبنان")   # يتبدل فرقها صيفاً +1 تلقائياً
AUTO_NOTE = {"مصر": "(صيفاً +3)", "فلسطين": "(صيفاً +3)", "لبنان": "(صيفاً +3)"}
AUTO_COUNTRIES = tuple(AUTO_NOTE)

def gmt_text(offset):
    return f"GMT+{int(offset)}"


def fmt_gmt_minutes(minutes):
    """GMT+3 أو GMT-5 أو GMT+5:30 من عدد الدقائق."""
    sign = "+" if minutes >= 0 else "-"
    h, m = divmod(abs(int(minutes)), 60)
    return f"GMT{sign}{h}" + (f":{m:02d}" if m else "")


def make_zone_spec(index):
    """إعداد التوقيت للدولة رقم index: منطقة مسماة (تتبدل تلقائياً) أو فرق ثابت."""
    name, std, zone = COUNTRIES[index]
    if zone:
        return {"zone": zone, "std": std, "label": name}
    return {"gmt_minutes": std * 60, "label": f"{name} {gmt_text(std)}"}


def zone_available(spec):
    """هل يمكن تحميل المنطقة المسماة في الإعداد؟ (الفرق اليدوي متاح دائماً)."""
    if not isinstance(spec, dict) or not spec.get("zone"):
        return True
    if ZoneInfo is None:
        return False
    try:
        ZoneInfo(spec["zone"])
        return True
    except Exception:   # noqa: BLE001 - ZoneInfoNotFoundError وغيره
        return False


# مناطق تُثبَّت يدوياً لأن حزمة tzdata المثبتة تعطي فرقاً قديماً لها: المغرب (والصحراء) توقيت GMT ثابت (UTC+0) منذ 2026-09-20
# (المرسوم 2.26.530، وتأكيد timeanddate.com وملف tzdata.zi نفسه). الحزمة المحمّلة تُرجع +1 فيُصحَّح هنا بدل الاعتماد عليها.
FIXED_ZONE_OVERRIDES = {"Africa/Casablanca": 0, "Africa/El_Aaiun": 0}


def zone_tzinfo(name):
    """tzinfo لاسم منطقة IANA مع تثبيت المناطق المعروفة بتغيير حديث غير مطبّق في حزمة tzdata."""
    if name in FIXED_ZONE_OVERRIDES:
        return timezone(timedelta(minutes=FIXED_ZONE_OVERRIDES[name]))
    return ZoneInfo(name)


def spec_tzinfo(spec):
    """tzinfo للإعداد، أو None. لا رجوع صامت للفرق القياسي: إن تعذّرت المنطقة المسماة نعيد None."""
    if not isinstance(spec, dict):
        return None
    if spec.get("zone"):
        if not zone_available(spec):
            logger.warning("منطقة زمنية غير متاحة على هذا الجهاز: %s (ثبّت tzdata: pip install tzdata)", spec["zone"])
            return None
        return zone_tzinfo(spec["zone"])
    try:
        return timezone(timedelta(minutes=int(spec["gmt_minutes"])))
    except (KeyError, TypeError, ValueError):
        return None


def spec_offset_minutes(spec, now=None):
    tz = spec_tzinfo(spec)
    if tz is None:
        return None
    now = now or datetime.now(timezone.utc)
    off = now.astimezone(tz).utcoffset()
    return int(off.total_seconds() // 60)


def capital_for_spec(spec):
    """عاصمة الدولة المختارة من القائمة، أو None إن كان التوقيت فرق GMT يدوياً (العاصمة غير معروفة)."""
    if isinstance(spec, dict) and spec.get("zone"):
        return CAPITALS.get(spec.get("label"))
    return None


def fetch_asr_sync(city, country, method, day):
    """أذان العصر من AlAdhan لعاصمة في يوم معين: (HH:MM، اسم المنطقة الزمنية) أو None عند الفشل."""
    key = (city, country, day.isoformat())
    if key in _ASR_CACHE:
        return _ASR_CACHE[key]
    from urllib.parse import urlencode
    from urllib.request import urlopen, Request
    url = ASR_API + "?" + urlencode({"city": city, "country": country, "method": method, "date": day.strftime("%d-%m-%Y")})
    try:
        with urlopen(Request(url, headers={"User-Agent": "azkar-bot"}), timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        asr = data["data"]["timings"]["Asr"]
        tzname = data["data"]["meta"]["timezone"]
        if not parse_time(asr[:5]):
            return None
    except Exception as exc:   # noqa: BLE001 - شبكة أو JSON أو صيغة غير متوقعة
        logger.warning("تعذّر جلب أذان العصر لـ %s: %s", city, sanitize(exc))
        return None
    value = (asr[:5], tzname)
    _ASR_CACHE[key] = value
    _ASR_LAST[(city, country)] = value
    if len(_ASR_CACHE) > 400:
        _ASR_CACHE.clear()
    return value


def asr_fire_time(city, country, method, now_utc, fetch=fetch_asr_sync):
    """موعد الإرسال القادم (aware UTC) = العصر + ساعة في عاصمة الدولة، أو None. fetch قابل للاستبدال للاختبار."""
    first = fetch(city, country, method, now_utc.date())
    if first is None:
        first = _ASR_LAST.get((city, country))
        if first is None:
            return None
    tzname = first[1]
    try:
        tz = zone_tzinfo(tzname)
    except Exception:   # noqa: BLE001
        return None
    local_today = now_utc.astimezone(tz).date()
    for offset in (0, 1):
        day = local_today + timedelta(days=offset)
        got = fetch(city, country, method, day) or _ASR_LAST.get((city, country))
        if got is None:
            return None
        h, m = parse_time(got[0])
        fire = datetime(day.year, day.month, day.day, h, m, tzinfo=tz) + timedelta(minutes=ASR_DELAY_MINUTES)
        if fire.astimezone(timezone.utc) > now_utc + timedelta(seconds=5):
            return fire.astimezone(timezone.utc)
    return None


def spec_label(spec, now=None):
    """نص الإعداد مع الفرق الحالي، مثل: مصر GMT+3 (يتبدل تلقائياً)."""
    if not isinstance(spec, dict):
        return None
    if spec.get("zone"):
        off = spec_offset_minutes(spec, now)
        label = f"{spec.get('label', spec['zone'])} {fmt_gmt_minutes(off)}"
        return label + (" (يتبدل تلقائياً)" if spec.get("label") in AUTO_COUNTRIES else "")
    return spec.get("label") or fmt_gmt_minutes(spec.get("gmt_minutes", 0))


def parse_gmt(text):
    """فرق GMT يدوي: +4، -5، 3، GMT+3، +5:30، بالأرقام العربية أيضاً. يعيد الدقائق أو None (المدى -12 إلى +14)."""
    if not isinstance(text, str):
        return None
    t = text.strip().translate(_DIGITS).upper().replace("−", "-").replace("–", "-").replace("٫", ":").replace(".", ":")
    t = re.sub(r"^(GMT|UTC)\s*", "", t).strip()
    m = re.fullmatch(r"([+-])?\s*(\d{1,2})(?::(\d{2}))?", t)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    minutes = sign * (int(m.group(2)) * 60 + int(m.group(3) or 0))
    if int(m.group(3) or 0) > 59 or not (-12 * 60 <= minutes <= 14 * 60):
        return None
    return minutes


MAX_INTERVAL_MINUTES = 100000   # حد أمان عملي؛ لا حد أدنى سوى دقيقة واحدة


def parse_minutes(text):
    """عدد دقائق صحيح من 1 فما فوق (أرقام عربية مقبولة) أو None."""
    if not isinstance(text, str):
        return None
    t = text.strip().translate(_DIGITS)
    if not re.fullmatch(r"\d{1,6}", t):
        return None
    n = int(t)
    return n if 1 <= n <= MAX_INTERVAL_MINUTES else None


def parse_window(text):
    """ساعتا النوم المكتوبتان (من ... إلى ...). يعيد ((س،د)،(س،د)) أو None."""
    if not isinstance(text, str):
        return None
    t = text.translate(_DIGITS)
    found = re.findall(r"\d{1,2}(?:[:.]\d{2})?", t)
    if len(found) != 2:
        return None
    a, b = parse_time(found[0]), parse_time(found[1])
    if not a or not b or a == b:
        return None
    return a, b

# أذكار الصباح والمساء: الرمز s = الصباح، m = المساء
DAILY_KINDS = {"s": ("morning", "أذكار الصباح", "🌅"), "m": ("evening", "أذكار المساء", "🌙")}
DAILY_PRESETS = {
    "s": ("05:00", "06:00", "07:00", "08:00"),
    "m": ("16:00", "17:00", "18:00", "19:00"),
}
AWAIT_TIME_SECONDS = 10 * 60   # مهلة كتابة الوقت بعد الضغط على «وقت آخر»

# تذكير الصيام: f = الاثنين والخميس، w = الأيام البيض (13 و14 و15 من الشهر الهجري).
# يصل مساء اليوم السابق للصيام (بتوقيت دولة المحادثة) بالوقت الذي يختاره المستخدم.
FAST_KINDS = {"f": ("الاثنين والخميس", "🌙"), "w": ("الأيام البيض", "🌕")}
FAST_PRESETS = ("18:00", "19:00", "20:00", "21:00")
FAST_DEFAULT_IMAGES = True
# الإعدادات الافتراضية: تذكير الصيام لكل المحادثات (إلا من عطّله صراحةً)، والصباح والمساء للمحادثات الجديدة فقط
DEFAULT_FAST_TIME = "20:00"
DEFAULT_DAILY_TIMES = {"s": "07:00", "m": "17:00"}
DEFAULT_TZ_SPEC = {"gmt_minutes": 180, "label": "مكة المكرمة GMT+3"}
APP = None   # يُضبط عند التشغيل ليجدول المحادثات الجديدة فور تسجيلها
WEEKDAY_AR = {0: "الاثنين", 3: "الخميس"}
FAST_TEXT_F = (
    "🌙 {when} {day} يُستحب صيامه.\n"
    "قال النبي ﷺ: «تُعرض الأعمال يوم الاثنين والخميس، فأحب أن يُعرض عملي وأنا صائم».\n"
    "رواه الترمذي.\n\n"
    "لإيقاف هذا التذكير: /siyam"
)
FAST_TEXT_W = (
    "🌕 {when} {n} من الشهر الهجري، وهو من الأيام البيض، يُستحب صيامه.\n"
    "قال النبي ﷺ لأبي ذر رضي الله عنه: «إذا صمتَ من الشهر ثلاثة أيام، فصُم ثلاث عشرة وأربع عشرة وخمس عشرة».\n"
    "رواه الترمذي والنسائي.\n\n"
    "لإيقاف هذا التذكير: /siyam"
)
FAST_TEXT_F_CH = (
    "🌙 تذكير بصيامك {when} {day} — يُستحب صيامه.\n"
    "قال النبي ﷺ: «تُعرض الأعمال يوم الاثنين والخميس، فأحب أن يُعرض عملي وأنا صائم».\n"
    "رواه الترمذي."
)
FAST_TEXT_W_CH = (
    "🌕 تذكير بصيامك {when} {n} من الشهر الهجري، وهو من الأيام البيض — يُستحب صيامه.\n"
    "قال النبي ﷺ لأبي ذر رضي الله عنه: «إذا صمتَ من الشهر ثلاثة أيام، فصُم ثلاث عشرة وأربع عشرة وخمس عشرة».\n"
    "رواه الترمذي والنسائي."
)
# مسار القنوات: لا أزرار ولا أوامر مكتوبة. التعليق وحده، ثم التسجيل.
CHANNEL_DAILY_CAPTIONS = {"s": "أذكار الصباح", "m": "أذكار المساء"}
PREDAWN_BEFORE_HOUR = 5   # وقت إرسال بين 00:00 و04:59 يصل فجر يوم الصيام نفسه (قبل الفجر) فيُقال «اليوم» لا «غداً»


def hijri_of(day, adj=0):
    """التاريخ الهجري (أم القرى) ليوم ميلادي، أو None إن تعذّر. adj = تقديم/تأخير يوم (-1 أو 0 أو +1) حسب رؤية الهلال في بلد المستخدم."""
    if Gregorian is None:
        return None
    try:
        day = day + timedelta(days=int(adj))
        h = Gregorian(day.year, day.month, day.day).to_hijri()
        return h.year, h.month, h.day
    except (ValueError, OverflowError):
        return None


def fast_blocked(h):
    """أيام لا يُصام فيها أو لا يُذكَّر: رمضان (فرض)، عيد الفطر (1 شوال)، الأضحى والتشريق (10 إلى 13 ذو الحجة)."""
    if h is None:
        return True
    _y, m, d = h
    return m == 9 or (m == 10 and d == 1) or (m == 12 and 10 <= d <= 13)


def fast_kinds_for(day, enabled, adj=0):
    """أنواع التذكير الواجب إرسالها عن صيام اليوم `day` (غداً بالنسبة لوقت الإرسال).
    تعيد قائمة قد تكون فارغة. الأيام البيض تغني عن رسالة الاثنين/الخميس إن اجتمعتا (رسالة واحدة)."""
    h = hijri_of(day, adj)
    if fast_blocked(h):
        return []
    out = []
    if "w" in enabled and h[2] in (13, 14, 15):
        out.append("w")
    elif "f" in enabled and day.weekday() in WEEKDAY_AR:
        out.append("f")
    return out


def fast_text(kind, day, adj=0, when="غداً"):
    if kind == "w":
        return FAST_TEXT_W.format(when=when, n=hijri_of(day, adj)[2])
    return FAST_TEXT_F.format(when=when, day=WEEKDAY_AR[day.weekday()])

SLEEP_TIMEZONES = (
    (0, "GMT+0 موريتانيا المغرب"),
    (1, "GMT+1 الجزائر تونس"),
    (2, "GMT+2 مصر (شتاء) السودان ليبيا فلسطين(شتاء) لبنان (شتاء)"),
    (3, "GMT+3 السعودية العراق الأردن سوريا الكويت قطر البحرين",
        "اليمن الصومال جزر القمر (ومصر وفلسطين ولبنان في الصيف)"),
)

logger = logging.getLogger("azkar_bot")


# ============================== التخزين ==============================

class ChatStore:
    """يحفظ المحادثات المسجّلة وإعدادات كل محادثة (النمط/المدة/الإيقاف/وقت النوم) في ملف JSON."""

    def __init__(self, path, backup_dir=None, keep=BACKUP_KEEP):
        self.path = path
        self.backup_dir = backup_dir or os.path.join(os.path.dirname(path) or ".", "chats_backups")
        self.keep = keep
        self.chats = {}
        self.last_backup_at = None
        self.last_error = None
        self.last_save_error = None
        self.startup_note = None
        self._deleted = set()          # مفاتيح حُذفت في هذه العملية: لا تُعاد من القرص عند الدمج
        self._last_saved_digest = None # بصمة آخر نسخة كتبناها: نعرف بها أن نسخة أخرى كتبت بعدنا
        self.load()

    @staticmethod
    def _read_chats(path):
        """يقرأ ملفاً ويعيد قاموس المحادثات، أو يرفع استثناءً إن كان تالفاً."""
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        chats = data.get("chats")
        if not isinstance(chats, dict):
            raise ValueError("بنية الملف غير صحيحة")
        return chats

    def load(self):
        """قراءة الملف. إن كان تالفاً يُحفظ كما هو باسم جديد (لا يُحذف) وتُستعاد آخر نسخة سليمة.
        وإن كان مفقوداً وتوجد نسخ احتياطية تُستعاد أحدثها. لا يبدأ البوت بسجل فارغ إن وُجدت نسخة سليمة."""
        try:
            self.chats = self._read_chats(self.path)
            self._last_saved_digest = self._file_digest()
            return
        except FileNotFoundError:
            reason = "missing"
        except (json.JSONDecodeError, OSError, ValueError, AttributeError):
            reason = "corrupt"
        if reason == "corrupt":
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            saved_as = f"{self.path}.corrupt-{stamp}"
            try:
                os.replace(self.path, saved_as)
                logger.warning("ملف البيانات تالف — حُفظ كما هو في %s", saved_as)
            except OSError:
                logger.exception("تعذّر حفظ الملف التالف")
        restored = self.restore_latest_backup()
        if restored:
            logger.warning("استُعيدت المحادثات (%d) من النسخة %s", len(self.chats), restored)
            self.startup_note = f"عند التشغيل كان ملف البيانات {'تالفاً' if reason == 'corrupt' else 'مفقوداً'} فاستُعيدت {len(self.chats)} محادثة من النسخة {os.path.basename(restored)}."
        else:
            self.chats = {}
            if reason == "corrupt":
                logger.warning("لا توجد نسخة احتياطية سليمة — سأبدأ بسجل جديد (الملف التالف محفوظ)")
                self.startup_note = "ملف البيانات تالف ولا توجد نسخة احتياطية سليمة: بدأ البوت بسجل فارغ والملف التالف محفوظ باسم .corrupt."

    # ---------- النسخ الاحتياطي ----------
    def list_backups(self):
        """النسخ الموجودة من الأحدث إلى الأقدم."""
        try:
            names = [n for n in os.listdir(self.backup_dir) if n.startswith("chats_data-") and n.endswith(".json")]
        except OSError:
            return []
        return [os.path.join(self.backup_dir, n) for n in sorted(names, reverse=True)]

    def latest_valid_backup(self):
        """أحدث نسخة سليمة: (المسار، قاموس المحادثات) أو None."""
        for path in self.list_backups():
            try:
                return path, self._read_chats(path)
            except (json.JSONDecodeError, OSError, ValueError, AttributeError):
                logger.warning("نسخة احتياطية غير سليمة: %s", path)
        return None

    def restore_latest_backup(self):
        found = self.latest_valid_backup()
        if not found:
            return None
        path, chats = found
        self.chats = chats
        self.save(replace=True)
        return path

    def backup_now(self):
        """نسخة احتياطية من الحالة الحالية. تُتجاهل إن كان السجل فارغاً أو لم يتغير منذ آخر نسخة.
        تعيد مسار النسخة الجديدة أو None."""
        self.last_error = None
        if not self.chats:
            return None
        payload = json.dumps({"chats": self.chats}, ensure_ascii=False, indent=2, sort_keys=True)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        existing = self.list_backups()
        if existing:
            try:
                with open(existing[0], "rb") as f:
                    if hashlib.sha256(f.read()).hexdigest() == digest:
                        return None
            except OSError:
                pass
        try:
            os.makedirs(self.backup_dir, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            target = os.path.join(self.backup_dir, f"chats_data-{stamp}-{digest[:6]}.json")
            fd, tmp_path = tempfile.mkstemp(dir=self.backup_dir, prefix=".bk_", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp_path, target)
            self.last_backup_at = datetime.now()
        except OSError as exc:
            logger.exception("فشل إنشاء النسخة الاحتياطية")
            self.last_error = str(exc)
            return None
        for old in self.list_backups()[self.keep:]:
            try:
                os.remove(old)
            except OSError:
                pass
        return target

    def _file_digest(self, path=None):
        """بصمة محتوى ملف السجل، أو None إن تعذّرت قراءته."""
        try:
            with open(path or self.path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return None

    def _merge_with_disk(self):
        """قبل الكتابة: إن كتبت نسخة أخرى في الملف بعدنا نضيف محادثاتها التي لا نملكها.
        لا يُحذف شيء، وعند التعارض في المحادثة نفسها تبقى نسختنا (الأحدث في هذه العملية)."""
        if self._last_saved_digest is None:
            return 0
        if self._file_digest() == self._last_saved_digest:
            return 0                       # الملف كما تركناه: لا شيء من نسخة أخرى
        try:
            with open(self.path, encoding="utf-8") as f:
                disk = json.load(f).get("chats")
        except (OSError, ValueError, AttributeError):
            return 0
        if not isinstance(disk, dict):
            return 0
        added = 0
        for key, value in disk.items():
            if key in self._deleted or key in self.chats:
                continue
            self.chats[key] = value
            added += 1
        if added:
            logger.warning("دُمجت %d محادثة كتبتها نسخة أخرى من البوت أثناء عملنا", added)
        return added

    def save(self, replace=False):
        """حفظ آمن: قفل بين العمليات، ثم دمج ما كتبته نسخة أخرى، ثم كتابة في ملف مؤقت واستبدال.
        replace=True للاستعادة: تُكتب الحالة كما هي بلا دمج."""
        self.last_save_error = None
        try:
            directory = os.path.dirname(self.path) or "."
            os.makedirs(directory, exist_ok=True)
            with data_write_lock():
                if not replace:
                    self._merge_with_disk()
                payload = json.dumps({"chats": self.chats}, ensure_ascii=False, indent=2)
                fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".chats_", suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.replace(tmp_path, self.path)
                self._last_saved_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                self._deleted.clear()
        except OSError as exc:
            self.last_save_error = str(exc)
            logger.exception("فشل حفظ ملف البيانات %s", self.path)

    @staticmethod
    def key(chat_id):
        return str(chat_id)

    def register(self, chat_id, title="", chat_type="private"):
        """يضيف المحادثة إن كانت جديدة. يعيد True إذا كانت إضافة جديدة."""
        k = self.key(chat_id)
        self._deleted.discard(k)
        if k in self.chats:
            return False
        self.chats[k] = {"mode": MODE_NORMAL, "title": title, "type": chat_type}
        if chat_type != "channel":
            self.chats[k]["daily"] = {kd: {"on": True, "time": t} for kd, t in DEFAULT_DAILY_TIMES.items()}
            self.chats[k]["auto_defaults"] = True
        self.save()
        if APP is not None and chat_type != "channel":
            try:
                schedule_daily(APP, int(chat_id))
                schedule_fast(APP, int(chat_id))
            except Exception:   # noqa: BLE001 - التسجيل لا يجوز أن يفشل بسبب الجدولة
                logger.exception("تعذّرت جدولة الإعدادات الافتراضية للمحادثة %s", chat_id)
        return True

    def unregister(self, chat_id):
        key = self.key(chat_id)
        self._deleted.add(key)             # لا تُعاد من القرص إن كتبتها نسخة أخرى
        if self.chats.pop(key, None) is not None:
            self.save()

    def set_mode(self, chat_id, mode):
        """تغيير النمط يمسح الذكر المحدد فقط ويحافظ على المدة التي اختارها المستخدم (الافتراضي 5)."""
        k = self.key(chat_id)
        if k in self.chats:
            info = self.chats[k]
            info["mode"] = mode
            info.pop("chosen", None)
            info.pop("jum3a_i", None)  # بدء دورة الجمعة من العبارة الأولى عند تغيير النمط
            info.setdefault("interval", 5)
        else:
            self.chats[k] = {"mode": mode, "title": "", "type": "unknown", "interval": 5}
        self.save()

    def jum3a_index(self, chat_id):
        """فهرس عبارة الجمعة التالية لهذه المحادثة (محفوظ في الملف ليبقى بعد إعادة التشغيل)."""
        i = self.chats.get(self.key(chat_id), {}).get("jum3a_i", 0)
        return i if isinstance(i, int) and 0 <= i < len(JUM3A_PHRASES) else 0

    def advance_jum3a(self, chat_id):
        info = self.chats.get(self.key(chat_id))
        if info is not None:
            info["jum3a_i"] = (self.jum3a_index(chat_id) + 1) % len(JUM3A_PHRASES)
            self.save()

    def get_mode(self, chat_id):
        return self.chats.get(self.key(chat_id), {}).get("mode", MODE_NORMAL)

    def set_ikhtiyar(self, chat_id, index, minutes):
        """تفعيل الذكر المحدد: النمط + فهرس الذكر + مدة التكرار."""
        k = self.key(chat_id)
        if k in self.chats:
            info = self.chats[k]
        else:
            info = {"title": "", "type": "unknown"}
            self.chats[k] = info
        info["mode"] = MODE_IKHTIYAR
        info["chosen"] = int(index)
        info["interval"] = int(minutes)
        self.save()

    def get_interval(self, chat_id):
        """مدة تكرار التذكير لهذه المحادثة بالدقائق (الافتراضي 5)."""
        minutes = self.chats.get(self.key(chat_id), {}).get("interval", INTERVAL_SECONDS // 60)
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            minutes = INTERVAL_SECONDS // 60
        return minutes if minutes > 0 else INTERVAL_SECONDS // 60

    def set_interval(self, chat_id, minutes):
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["interval"] = max(1, int(minutes))
            self.save()

    def is_paused(self, chat_id):
        return bool(self.chats.get(self.key(chat_id), {}).get("paused", False))

    def set_paused(self, chat_id, paused):
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["paused"] = bool(paused)
            self.save()

    # ---------- التوقيت (مشترك للنوم والصباح والمساء) ----------
    def set_tz(self, chat_id, spec):
        k = self.key(chat_id)
        if k in self.chats and isinstance(spec, dict):
            self.chats[k]["tz"] = spec
            self.save()

    def get_tz_spec(self, chat_id, prefer="daily"):
        """إعداد التوقيت: منطقة النوم الصريحة أولاً عند طلبها، ثم الحديث (tz)، ثم القديم (فرق بالساعات)."""
        info = self.chats.get(self.key(chat_id), {})
        if prefer == "sleep" and info.get("sleep_explicit"):
            zone = info.get("sleep_zone")
            if isinstance(zone, dict) and zone.get("zone"):
                return dict(zone)                # منطقة كاملة: تتبع التبديل الموسمي
            if info.get("sleep_tz") is not None:
                try:
                    minutes = int(round(float(info["sleep_tz"]) * 60))
                except (TypeError, ValueError):
                    minutes = None
                if minutes is not None:
                    return {"gmt_minutes": minutes,
                            "label": info.get("sleep_label") or fmt_gmt_minutes(minutes)}
        if isinstance(info.get("tz"), dict):
            return info["tz"]
        legacy = []
        if "daily_tz" in info:
            legacy.append((info["daily_tz"], info.get("daily_tz_label")))
        if "sleep_tz" in info and info.get("sleep_on"):
            legacy.append((info["sleep_tz"], info.get("sleep_label")))
        if prefer == "sleep":
            legacy.reverse()
        for off, label in legacy:
            try:
                off = int(off)
            except (TypeError, ValueError):
                continue
            return {"gmt_minutes": off * 60, "label": label or gmt_text(off)}
        return None

    def get_tzinfo(self, chat_id, prefer="daily"):
        return spec_tzinfo(self.get_tz_spec(chat_id, prefer))

    def set_sleep_zone(self, chat_id, spec, label=None):
        """منطقة نوم اختارها صاحبها صراحةً: spec منطقة كاملة (dict) أو عدد ساعات (GMT يدوي).
        المنطقة الكاملة تُحفظ كما هي في sleep_zone لتتبع التبديل الموسمي بدل تثبيت فرق."""
        k = self.key(chat_id)
        if k not in self.chats:
            return
        info = self.chats[k]
        if isinstance(spec, dict):
            info["sleep_zone"] = dict(spec)
            off = spec_offset_minutes(spec)
            if off is not None:
                info["sleep_tz"] = off / 60
            info["sleep_label"] = spec_label(spec) or label or info.get("sleep_label")
        else:
            info.pop("sleep_zone", None)
            info["sleep_tz"] = spec
            if label:
                info["sleep_label"] = label
        info["sleep_on"] = True
        info["sleep_explicit"] = True
        self.save()

    def clear_sleep_zone(self, chat_id):
        """إلغاء المنطقة الصريحة: يعود وقت النوم إلى دولة المحادثة."""
        k = self.key(chat_id)
        if k in self.chats and self.chats[k].pop("sleep_explicit", None) is not None:
            self.chats[k].pop("sleep_label", None)
            self.chats[k].pop("sleep_zone", None)
            self.save()

    def get_sleep_tz(self, chat_id):
        """فرق التوقيت الحالي بالساعات إذا كان وقت النوم مفعّلاً، وإلا None."""
        info = self.chats.get(self.key(chat_id), {})
        if not info.get("sleep_on"):
            return None
        spec = self.get_tz_spec(chat_id, "sleep")
        if spec is None:
            return 3   # القيمة القديمة الافتراضية
        off = spec_offset_minutes(spec)
        return off / 60 if off is not None else 3

    def set_sleep(self, chat_id, enabled, tz=3, label=None):
        k = self.key(chat_id)
        if k in self.chats:
            info = self.chats[k]
            info["sleep_on"] = bool(enabled)
            info["sleep_tz"] = int(round(tz))
            if label:
                info["sleep_label"] = label
            elif not enabled:
                pass
            else:
                info.pop("sleep_label", None)
            self.save()

    def get_sleep_label(self, chat_id):
        info = self.chats.get(self.key(chat_id), {})
        if info.get("sleep_explicit"):
            spec = self.get_tz_spec(chat_id, "sleep")
            label = (spec_label(spec) if isinstance(spec, dict) else None) or info.get("sleep_label")
            if label:
                return label                 # نفس مصدر get_sleep_tz كي يتفق التأكيد مع التسمية
        if isinstance(info.get("tz"), dict):
            return spec_label(info["tz"])
        if info.get("sleep_label"):
            return info["sleep_label"]
        tz = self.get_sleep_tz(chat_id)
        return None if tz is None else sleep_tz_label(int(tz))

    def set_sleep_window(self, chat_id, start, end):
        """start/end: (ساعة، دقيقة). يحفظ ساعات النوم اليدوية."""
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["sleep_from"] = format_time(*start)
            self.chats[k]["sleep_to"] = format_time(*end)
            self.save()

    def get_sleep_window(self, chat_id):
        """((س،د)،(س،د)): المحفوظ أو الافتراضي 23:00 إلى 06:00."""
        info = self.chats.get(self.key(chat_id), {})
        a, b = parse_time(info.get("sleep_from") or ""), parse_time(info.get("sleep_to") or "")
        if a and b and a != b:
            return a, b
        return (SLEEP_START_HOUR, 0), (SLEEP_END_HOUR, 0)

    # ---------- أذكار الصباح والمساء ----------
    def set_daily_tz(self, chat_id, offset, label):
        """(قديم) فرق صحيح بالساعات. الواجهات الجديدة تستعمل set_tz."""
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["daily_tz"] = int(offset)
            self.chats[k]["daily_tz_label"] = label
            self.save()

    def has_own_tz(self, chat_id):
        return self.get_tz_spec(chat_id, "daily") is not None

    def get_tzinfo_daily(self, chat_id):
        """توقيت الصباح والمساء والصيام: دولة المحادثة، وإلا توقيت مكة الافتراضي."""
        return spec_tzinfo(self.get_tz_spec(chat_id, "daily") or DEFAULT_TZ_SPEC)

    def get_daily_tz(self, chat_id):
        """(الفرق الحالي بالساعات، النص): دولة المحادثة، وإلا توقيت مكة الافتراضي."""
        spec = self.get_tz_spec(chat_id, "daily") or DEFAULT_TZ_SPEC
        if spec is None:
            return None
        off = spec_offset_minutes(spec)
        if off is None:
            return None
        return off / 60, spec_label(spec)

    def get_daily(self, chat_id, kind):
        """إعداد الصباح أو المساء: {'on': bool, 'time': 'HH:MM' أو None}."""
        entry = self.chats.get(self.key(chat_id), {}).get("daily", {}).get(kind, {})
        t = entry.get("time")
        valid = t if parse_time(t or "") else None
        asr = bool(entry.get("asr"))
        return {"on": bool(entry.get("on")) and (bool(valid) or asr), "time": valid, "asr": asr}

    def set_daily(self, chat_id, kind, on=None, time_str=None, asr=None):
        k = self.key(chat_id)
        if k not in self.chats:
            return
        daily = self.chats[k].setdefault("daily", {})
        entry = daily.setdefault(kind, {})
        if on is not None:
            entry["on"] = bool(on)
        if time_str is not None:
            entry["time"] = time_str
        if asr is not None:
            entry["asr"] = bool(asr)
        self.save()

    # ---------- تذكير الصيام ----------
    def get_fast(self, chat_id, kind):
        info = self.chats.get(self.key(chat_id), {})
        entry = info.get("fast", {}).get(kind, {})
        if "on" not in entry and info.get("type") != "channel" and self.key(chat_id) in self.chats and info.get("auto_defaults"):
            # محادثة جديدة (سُجّلت بعد الإصدار 11) لم تضبط شيئاً: الافتراضي مفعّل مساء اليوم السابق للصيام.
            # المحادثات القديمة (بلا auto_defaults) تبقى كما كانت: لا تذكير صيام إلا إن فعّله المستخدم
            return {"on": True, "time": entry.get("time") if parse_time(entry.get("time") or "") else DEFAULT_FAST_TIME}
        t = entry.get("time")
        valid = t if parse_time(t or "") else None
        return {"on": bool(entry.get("on")) and bool(valid), "time": valid}

    def set_fast(self, chat_id, kind, on=None, time_str=None):
        k = self.key(chat_id)
        if k not in self.chats:
            return
        entry = self.chats[k].setdefault("fast", {}).setdefault(kind, {})
        if on is not None:
            entry["on"] = bool(on)
        if time_str is not None:
            entry["time"] = time_str
        self.save()

    def hijri_adj(self, chat_id):
        v = self.chats.get(self.key(chat_id), {}).get("fast", {}).get("hijri_adj", 0)
        return v if v in (-1, 0, 1) else 0

    def set_hijri_adj(self, chat_id, adj):
        k = self.key(chat_id)
        if k in self.chats and adj in (-1, 0, 1):
            self.chats[k].setdefault("fast", {})["hijri_adj"] = adj
            self.save()

    def open_settings(self, chat_id):
        return bool(self.chats.get(self.key(chat_id), {}).get("open_settings", False))

    def set_open_settings(self, chat_id, on):
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["open_settings"] = bool(on)
            self.save()

    def is_group(self, chat_id):
        return self.chats.get(self.key(chat_id), {}).get("type", "private") not in ("private", "unknown", "channel")

    def fast_images(self, chat_id):
        v = self.chats.get(self.key(chat_id), {}).get("fast", {}).get("images")
        return FAST_DEFAULT_IMAGES if v is None else bool(v)

    def set_fast_images(self, chat_id, on):
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k].setdefault("fast", {})["images"] = bool(on)

    def fast_images_for(self, chat_id, kind):
        """صور نوع صيام بعينه: إعداد النوع إن وُجد، وإلا الإعداد العام (كما كان)."""
        fast = self.chats.get(self.key(chat_id), {}).get("fast", {})
        per = fast.get("images_by_kind")
        if isinstance(per, dict) and kind in per:
            return bool(per[kind])
        return self.fast_images(chat_id)

    def set_fast_images_for(self, chat_id, kind, on):
        """مفتاح صور مستقل لكل نوع صيام في القناة."""
        k = self.key(chat_id)
        if k in self.chats and kind in FAST_KINDS:
            per = self.chats[k].setdefault("fast", {}).setdefault("images_by_kind", {})
            if isinstance(per, dict):
                per[kind] = bool(on)
                self.save()

    def daily_media(self, chat_id):
        """التسجيل/الصورة مع أذكار الصباح والمساء: مفعّل تلقائياً لكل المحادثات حتى يلغيه صاحبها يدوياً."""
        v = self.chats.get(self.key(chat_id), {}).get("daily_media")
        return True if v is None else bool(v)

    def set_daily_media(self, chat_id, on):
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["daily_media"] = bool(on)
            self.save()

    def all_chats(self):
        return dict(self.chats)


DATA_LOCK_FILE = os.path.join(DATA_DIR, "chats_data.lock")
DATA_LOCK_TIMEOUT = 1.5      # ثوانٍ: مهلة قصيرة، وبعدها نكتب بلا قفل بدل أن يتعطّل البوت


@contextlib.contextmanager
def data_write_lock(timeout=DATA_LOCK_TIMEOUT, path=None):
    """قفل ملف بين العمليات قبل الكتابة في سجل المحادثات: يمنع نسختين من الكتابة في اللحظة نفسها.
    عند تعذّر القفل خلال المهلة يُسجَّل تحذير ونمضي (لا يتعطّل البوت أبداً بسبب القفل)."""
    lock_path = path or DATA_LOCK_FILE
    handle, locked = None, False
    if fcntl is not None:
        try:
            handle = open(lock_path, "a+")
        except OSError as exc:
            logger.warning("تعذّر فتح ملف قفل الكتابة %s: %s — سأكتب بلا قفل", lock_path, sanitize(exc))
            handle = None
    if handle is not None:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    logger.warning("لم أستطع أخذ قفل الكتابة خلال %.1f ثانية — سأكتب بلا قفل", timeout)
                    break
                time.sleep(0.02)
    try:
        yield locked
    finally:
        if handle is not None:
            if locked:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                handle.close()
            except OSError:
                pass


store = ChatStore(DATA_FILE, BACKUP_DIR)


def as_chat_id(key):
    """معرّف المحادثة الرقمي من مفتاح السجل، أو None إن كان المفتاح غير رقمي (ملف معدّل يدوياً مثلاً).
    مفتاح واحد غير رقمي يجب ألا يمنع الإقلاع ولا يوقف رسالة للجميع."""
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


# ============================== المنطق ==============================

def reminder_text(chat_id):
    """النص المرسل حسب نمط المحادثة: ذكر عشوائي، رسالة الجمعة الحرفية، أو الذكر المحدد."""
    mode = store.get_mode(chat_id)
    if mode == MODE_JUM3A:
        return JUM3A_PHRASES[store.jum3a_index(chat_id)]
    if mode == MODE_IKHTIYAR:
        index = store.chats.get(store.key(chat_id), {}).get("chosen")
        if isinstance(index, int) and 0 <= index < len(ADHKAR):
            return ADHKAR[index]
    return random.choice(ADHKAR)


def in_window(minute_of_day, start, end):
    """هل الدقيقة ضمن النافذة [start, end) مع العبور بعد منتصف الليل؟ start/end: (س،د)."""
    a, b = start[0] * 60 + start[1], end[0] * 60 + end[1]
    return a <= minute_of_day < b if a < b else (minute_of_day >= a or minute_of_day < b)


def sleep_active(chat_id, now=None):
    """هل وقت النوم مفعّل وهل الآن ضمن ساعات النوم (الافتراضي 23:00-06:00) بتوقيت المحادثة المختار؟"""
    if store.get_sleep_tz(chat_id) is None:
        return False
    tz = store.get_tzinfo(chat_id, "sleep")
    if tz is None:   # منطقة محفوظة تعذّر تحميلها: لا نخمّن ولا نرسل في وقت قد يكون نوماً؛ نمتنع ونسجّل تحذيراً وتبقى الإعدادات
        logger.warning("وقت النوم مفعّل للمحادثة %s لكن منطقتها الزمنية غير متاحة: أمتنع عن إرسال التذكير (ثبّت tzdata)", chat_id)
        return True
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(tz)
    start, end = store.get_sleep_window(chat_id)
    return in_window(local.hour * 60 + local.minute, start, end)


# ---------- أدوات أذكار الصباح والمساء ----------

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def parse_time(text):
    """يحوّل نص الوقت (نظام 24 ساعة) إلى (ساعة، دقيقة) أو None. يقبل 6 و6:30 و06:30 و6.30 والأرقام العربية."""
    if not isinstance(text, str):
        return None
    t = text.strip().translate(_DIGITS).replace("٫", ":").replace("：", ":").replace(".", ":")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", t)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) is not None else 0
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def format_time(hour, minute):
    return f"{hour:02d}:{minute:02d}"


def load_daily_items(kind):
    """نصوص الصباح أو المساء من ملف المحتوى. تعيد قائمة فارغة إن لم يُعتمد المحتوى بعد."""
    data = read_content_data()
    if not isinstance(data, dict) or data.get("approved") is not True:
        return []
    items = data.get(DAILY_KINDS[kind][0], [])
    good = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
            good.append(item)
    return good


def render_daily_item(kind, index):
    """نص الذكر رقم index مع العدد والمصدر، أو None إن كان خارج النطاق."""
    items = load_daily_items(kind)
    if not (0 <= index < len(items)):
        return None
    item = items[index]
    parts = [f"{DAILY_KINDS[kind][1]} ({index + 1}/{len(items)})", "", item["text"].strip()]
    if item.get("count"):
        parts += ["", f"التكرار: {item['count']}"]
    if item.get("source"):
        parts += ["", f"المصدر: {item['source']}"]
    return "\n".join(parts)


def sleep_window_contains(hour, chat_id=None, minute=0):
    start, end = store.get_sleep_window(chat_id) if chat_id is not None else ((SLEEP_START_HOUR, 0), (SLEEP_END_HOUR, 0))
    return in_window(hour * 60 + minute, start, end)


ADMIN_STATUSES = (ChatMember.ADMINISTRATOR, ChatMember.OWNER)
ADMIN_CACHE_SECONDS = 60
NOT_ADMIN_TEXT = "هذا الأمر للمشرفين فقط."


async def is_chat_admin(update, context):
    """في الخاص: الجميع. في المجموعات: المشرفون ومالك المجموعة فقط (والمشرف المجهول). عند تعذّر التحقق: لا."""
    chat = update.effective_chat
    if chat is None:
        return False
    if chat.type == "private":
        return True
    if chat.type == "channel":   # القناة: صاحبها أو مشرف فيها فقط (كانت True للجميع)
        user = update.effective_user
        if user is None:
            return False
        return await can_manage_channel(context.bot, chat.id, user.id)
    message = update.effective_message
    if update.callback_query is None and message is not None:
        sender_chat = getattr(message, "sender_chat", None)
        if sender_chat is not None and sender_chat.id == chat.id:
            return True  # مشرف يرسل باسم المجموعة (مجهول)
    user = update.effective_user
    if user is None:
        return False
    cache = context.application.bot_data.setdefault("admin_cache", {})
    key = (chat.id, user.id)
    now = time.monotonic()
    hit = cache.get(key)
    if hit and now - hit[1] < ADMIN_CACHE_SECONDS:
        return hit[0]
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
    except TelegramError:
        logger.warning("تعذّر التحقق من صلاحية %s في %s", user.id, chat.id)
        return False
    ok = member.status in ADMIN_STATUSES
    cache[key] = (ok, now)
    return ok


async def can_edit_settings(update, context):
    """المشرف دائماً. وفي المجموعة التي فعّل مشرفها «الإعدادات للجميع»: أي عضو."""
    if await is_chat_admin(update, context):
        return True
    chat = update.effective_chat
    return bool(chat is not None and chat.type in ("group", "supergroup") and store.open_settings(chat.id))


CHANNEL_PRIVATE_ONLY_TEXT = (
    "⚙️ إعدادات القناة من الخاص فقط، حتى لا تصل القناة أوامر ولا تأكيدات ولا أزرار.\n"
    "افتح محادثتي الخاصة وأرسل /qana (أو اضغط «📢 إعدادات القنوات») لتضبط كل شيء."
)


async def reply_channel_command_in_private(bot, user):
    """أمر كُتب داخل قناة: لا شيء يُرسل إلى القناة ولا إعداد يُغيَّر — توجيه واحد في الخاص إن وُجد."""
    if user is None or getattr(user, "is_bot", False):
        return False
    if not has_private_chat(user.id):
        return False
    try:
        await bot.send_message(user.id, CHANNEL_PRIVATE_ONLY_TEXT)
        return True
    except TelegramError as exc:
        logger.warning("تعذّر توجيه أمر القناة إلى خاص %s: %s", user.id, sanitize(exc))
        return False


def admin_only(handler):
    """يغلّف أمراً: في المجموعات يُتجاهل بصمت إن لم يكن مرسله مشرفاً (أو عضواً والإعدادات مفتوحة للجميع).
    وفي القناة: لا تنفيذ ولا ردّ داخل القناة — المشرف يُوجَّه إلى الخاص وحده."""
    async def wrapper(update, context):
        chat = update.effective_chat
        if chat is not None and chat.type == "channel":
            if not await is_chat_admin(update, context):
                return
            await reply_channel_command_in_private(context.bot, update.effective_user)
            return
        if not await can_edit_settings(update, context):
            return
        await handler(update, context)
    wrapper.__name__ = handler.__name__
    return wrapper


def daily_job_name(chat_id, kind):
    return f"d:{chat_id}:{kind}"


def cancel_daily(application, chat_id, kind=None):
    for k in (kind,) if kind else DAILY_KINDS:
        for job in application.job_queue.get_jobs_by_name(daily_job_name(chat_id, k)):
            job.schedule_removal()


def schedule_daily(application, chat_id):
    """يعيد جدولة أذكار الصباح والمساء لهذه المحادثة من إعداداتها المحفوظة."""
    cancel_daily(application, chat_id)
    tzinfo = store.get_tzinfo_daily(chat_id)
    if tzinfo is None:
        return
    for kind in DAILY_KINDS:
        cfg = store.get_daily(chat_id, kind)
        parsed = parse_time(cfg["time"] or "")
        if cfg["on"] and kind == "m" and cfg["asr"] and capital_for_spec(store.get_tz_spec(chat_id, "daily")):
            # المساء بعد العصر بساعة: يُحسب الموعد من AlAdhan لعاصمة الدولة ويتجدد يومياً
            application.job_queue.run_once(
                resolve_asr_job, when=1, chat_id=int(chat_id), name=daily_job_name(chat_id, kind), data=kind)
            continue
        if not (cfg["on"] and parsed):
            continue   # عاصمة غير معروفة ولا وقت ثابت محفوظ: لا إرسال (يُبلَّغ عنه)
        application.job_queue.run_daily(
            send_daily_prompt,
            time=dtime(parsed[0], parsed[1], tzinfo=tzinfo),
            chat_id=int(chat_id),
            name=daily_job_name(chat_id, kind),
            data=kind,
        )


async def resolve_asr_job(context: ContextTypes.DEFAULT_TYPE):
    """يحسب موعد العصر + ساعة القادم للمحادثة ويجدول إرسال واحداً؛ يعيد المحاولة إن تعذّر الحساب."""
    chat_id, kind = context.job.chat_id, context.job.data
    cfg = store.get_daily(chat_id, kind)
    cap = capital_for_spec(store.get_tz_spec(chat_id, "daily"))
    if not (cfg["on"] and cfg["asr"] and cap):
        return
    name = daily_job_name(chat_id, kind)
    fire = await asyncio.to_thread(asr_fire_time, cap[0], cap[1], cap[2], datetime.now(timezone.utc))
    if fire is None:
        logger.warning("لم يُحسب موعد العصر للمحادثة %s؛ إعادة المحاولة بعد نصف ساعة", chat_id)
        context.application.job_queue.run_once(resolve_asr_job, when=ASR_RETRY_SECONDS, chat_id=chat_id, name=name, data=kind)
        return
    context.application.job_queue.run_once(send_asr_prompt, when=fire, chat_id=chat_id, name=name, data=kind)


async def send_asr_prompt(context: ContextTypes.DEFAULT_TYPE):
    """يرسل رسالة المساء في موعدها ثم يجدول اليوم التالي."""
    await send_daily_prompt(context)
    context.application.job_queue.run_once(
        resolve_asr_job, when=60, chat_id=context.job.chat_id, name=context.job.name, data=context.job.data)


def fast_job_name(chat_id, kind):
    return f"fs:{chat_id}:{kind}"


def cancel_fast(application, chat_id, kind=None):
    for k in (kind,) if kind else FAST_KINDS:
        for job in application.job_queue.get_jobs_by_name(fast_job_name(chat_id, k)):
            job.schedule_removal()


def schedule_fast(application, chat_id):
    """يعيد جدولة تذكيري الصيام لهذه المحادثة من إعداداتها المحفوظة (بتوقيت دولتها)."""
    cancel_fast(application, chat_id)
    tzinfo = store.get_tzinfo_daily(chat_id)
    if tzinfo is None:
        return
    for kind in FAST_KINDS:
        cfg = store.get_fast(chat_id, kind)
        parsed = parse_time(cfg["time"] or "")
        if not (cfg["on"] and parsed):
            continue
        application.job_queue.run_daily(
            send_fast_prompt,
            time=dtime(parsed[0], parsed[1], tzinfo=tzinfo),
            chat_id=int(chat_id),
            name=fast_job_name(chat_id, kind),
            data=kind,
        )


def fast_text_channel(kind, day, adj=0, when="غداً"):
    """نص تذكير الصيام للقناة: نفس الحديث، بلا سطر أوامر."""
    if kind == "w":
        return FAST_TEXT_W_CH.format(when=when, n=hijri_of(day, adj)[2])
    return FAST_TEXT_F_CH.format(when=when, day=WEEKDAY_AR[day.weekday()])


async def send_channel_daily(bot, chat_id, kind):
    """مسار القنوات لأذكار الصباح والمساء: الصورة وتعليق واحد فقط، ثم التسجيل. بلا أزرار وبلا أوامر."""
    caption = CHANNEL_DAILY_CAPTIONS.get(kind)
    if not caption:
        return
    if not store.daily_media(chat_id):      # أُلغيت الصورة والتسجيل لهذه القناة: النص وحده
        await safe_send(lambda: bot.send_message(chat_id=chat_id, text=caption))
        return
    photo = owner_store.fast_photo("d:" + kind)
    sent = False
    if photo:
        try:
            await safe_send(lambda: bot.send_photo(chat_id=chat_id, photo=photo["file_id"], caption=caption))
            sent = True
        except TelegramError as exc:
            logger.warning("تعذّر إرسال صورة %s إلى القناة %s: %s", caption, chat_id, sanitize(exc))
    if not sent:
        await safe_send(lambda: bot.send_message(chat_id=chat_id, text=caption))
    entry = owner_store.audio(kind)
    if entry:
        try:
            await safe_send(lambda: send_media_by_id(bot, chat_id, entry))
        except TelegramError as exc:
            logger.warning("تعذّر إرسال تسجيل %s إلى القناة %s: %s", caption, chat_id, sanitize(exc))


async def send_channel_fast(bot, chat_id, kind, target, adj, when):
    """مسار القنوات لتذكير الصيام: الصورة مع نصها، بلا أزرار وبلا أمر مكتوب."""
    text = fast_text_channel(kind, target, adj, when)
    photo = None
    if not store.fast_images_for(chat_id, kind):
        photo = None                          # صور هذا النوع ملغاة: النص وحده
    elif kind == "f":
        day_key = {0: "f:mon", 3: "f:thu"}.get(target.weekday())
        photo = (owner_store.fast_photo(day_key) if day_key else None) or owner_store.fast_photo(kind)
    else:
        photo = owner_store.fast_photo(kind)
    if photo and len(text) <= 1024:
        await safe_send(lambda: bot.send_photo(chat_id=chat_id, photo=photo["file_id"], caption=text))
        return
    if photo:
        await safe_send(lambda: bot.send_photo(chat_id=chat_id, photo=photo["file_id"]))
    await safe_send(lambda: bot.send_message(chat_id=chat_id, text=text))


async def send_fast_prompt(context: ContextTypes.DEFAULT_TYPE):
    """في موعد التذكير: إن كان غداً يوم صيام مستحب لهذه المحادثة تُرسل رسالة واحدة (مع الصورة إن وُجدت وكانت مفعّلة)."""
    chat_id, kind = context.job.chat_id, context.job.data
    if kind not in FAST_KINDS or store.is_paused(chat_id):
        return
    tzinfo = store.get_tzinfo_daily(chat_id)
    if tzinfo is None or not store.get_fast(chat_id, kind)["on"]:
        return
    # وقت بين 00:00 و04:59: يصل قبل فجر يوم الصيام نفسه فيُحسب اليوم ويُقال «اليوم»؛ وإلا يُحسب الغد ويُقال «غداً»
    parsed = parse_time(store.get_fast(chat_id, kind)["time"] or "")
    predawn = bool(parsed and parsed[0] < PREDAWN_BEFORE_HOUR)
    target = datetime.now(tzinfo).date() + timedelta(days=0 if predawn else 1)
    adj = store.hijri_adj(chat_id)
    enabled = {k for k in FAST_KINDS if store.get_fast(chat_id, k)["on"]}
    wanted = fast_kinds_for(target, enabled, adj)
    if kind not in wanted:
        # رسالة الأيام البيض تُرسل من مهمتها هي؛ ومهمة الاثنين/الخميس تسكت إن أغنت عنها
        return
    if chat_type_of(chat_id) == "channel":      # مسار القنوات المستقل: بلا أزرار وبلا أوامر
        try:
            await send_channel_fast(context.bot, chat_id, kind, target, adj, "اليوم" if predawn else "غداً")
        except Forbidden:
            forget_chat(context, chat_id)
        except BadRequest as exc:
            lowered = str(exc).lower()
            if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
                forget_chat(context, chat_id)
            else:
                logger.warning("تعذر إرسال تذكير صيام القناة %s إلى %s: %s", kind, chat_id, exc)
        except TelegramError:
            logger.exception("خطأ أثناء إرسال تذكير صيام القناة %s إلى %s", kind, chat_id)
        return
    text = fast_text(kind, target, adj, "اليوم" if predawn else "غداً")
    rows = [[InlineKeyboardButton("⏹ إيقاف تذكير الصيام", callback_data="fs:all:stop"),
             InlineKeyboardButton("🕒 تعديل الوقت", callback_data=f"fs:{kind}:time")]]
    if not store.has_own_tz(chat_id):
        rows.append([InlineKeyboardButton("🌍 تغيير الدولة", callback_data=f"fs:{kind}:zone")])
    rows.append([InlineKeyboardButton("⚙️ إعدادات الصيام", callback_data="menu:fast")])
    markup = InlineKeyboardMarkup(rows)
    photo = None
    if store.fast_images(chat_id):
        if kind == "f":
            day_key = {0: "f:mon", 3: "f:thu"}.get(target.weekday())
            photo = (owner_store.fast_photo(day_key) if day_key else None) or owner_store.fast_photo(kind)
        else:
            photo = owner_store.fast_photo(kind)
    try:
        if photo:
            try:
                if len(text) <= 1024:
                    await safe_send(lambda: context.bot.send_photo(chat_id=chat_id, photo=photo["file_id"], caption=text, reply_markup=markup))
                    return
                await safe_send(lambda: context.bot.send_photo(chat_id=chat_id, photo=photo["file_id"]))
            except Forbidden:
                raise
            except TelegramError as exc:
                logger.warning("تعذّر إرسال صورة تذكير الصيام إلى %s: %s", chat_id, sanitize(exc))
                notify_owner_later(context.bot, f"⚠️ تعذّر إرسال صورة تذكير {FAST_KINDS[kind][0]}، أُرسل النص وحده. قد يلزم رفعها من جديد.", key=f"fastimg:{kind}", gap=3600)
        await safe_send(lambda: context.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup))
    except Forbidden:
        forget_chat(context, chat_id)
    except BadRequest as exc:
        lowered = str(exc).lower()
        if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
            forget_chat(context, chat_id)
        else:
            logger.warning("تعذر إرسال تذكير الصيام إلى %s: %s", chat_id, exc)
    except TelegramError:
        logger.exception("خطأ أثناء إرسال تذكير الصيام إلى %s", chat_id)


def cancel_scheduled(application, chat_id):
    for job in application.job_queue.get_jobs_by_name(str(chat_id)):
        job.schedule_removal()


def schedule_for_chat(application, chat_id, replace=False):
    """جدولة التذكير لهذه المحادثة حسب النمط والمدة المحفوظة له (أي مدة من 1 إلى 100000 دقيقة)."""
    name = str(chat_id)
    if not replace and application.job_queue.get_jobs_by_name(name):
        return
    cancel_scheduled(application, chat_id)
    interval = store.get_interval(chat_id) * 60
    application.job_queue.run_repeating(
        send_reminder,
        interval=interval,
        first=interval,
        chat_id=int(chat_id),
        name=name,
    )


def forget_chat(context, chat_id):
    """حذف المحادثة من السجل وإلغاء مهمتها (عند الحظر أو الطرد أو اختفاء المحادثة)."""
    label = chat_label(chat_id)
    store.unregister(chat_id)
    cancel_scheduled(context.application, chat_id)
    cancel_daily(context.application, chat_id)
    cancel_fast(context.application, chat_id)
    notify_owner_later(context.bot, f"➖ أُزيلت المحادثة من السجل (حظر أو طرد أو اختفاء): {label}", key=f"gone:{chat_id}", gap=60)


RETRY_DELAYS = (2, 5)  # ثوانٍ بين محاولات الإرسال عند أخطاء الشبكة (2 ثم 5)
FLOOD_WAIT_CAP = 30    # أقصى انتظار نلتزم به عند حدّ تيليجرام (RetryAfter) داخل المهمة


async def safe_send(send_call, tries=2, cap=FLOOD_WAIT_CAP):
    """إرسال واحد مع إعادة محاولة عند حدّ معدل تيليجرام (RetryAfter) فقط.
    أي خطأ آخر يمرّ كما هو إلى معالجه الأصلي، فلا يتغيّر سلوك بقية الأخطاء."""
    for attempt in range(1, tries + 1):
        try:
            return await send_call()
        except RetryAfter as exc:
            if attempt >= tries:
                raise
            await asyncio.sleep(min(max(int(getattr(exc, "retry_after", 1) or 1), 1), cap))


async def send_with_retries(send_call, chat_id, delays=RETRY_DELAYS):
    """ينفّذ إرسالاً واحداً ويعيد المحاولة عند أخطاء الشبكة (TimedOut/NetworkError) وعند حدّ تيليجرام (RetryAfter).
    Forbidden وBadRequest يمرّان فوراً إلى المُستدعي: BadRequest صنف فرعي من NetworkError، فلا يجوز أن يُبتلع هنا."""
    attempts = len(delays) + 1
    wait_override = None
    for attempt in range(1, attempts + 1):
        if attempt > 1:
            await asyncio.sleep(delays[attempt - 2] if wait_override is None else wait_override)
        wait_override = None
        try:
            return await send_call()
        except (Forbidden, BadRequest):
            raise
        except RetryAfter as exc:      # حدّ تيليجرام: انتظار ثم محاولة أخرى، وليس عيب صلاحيات
            wait_override = min(max(int(getattr(exc, "retry_after", 1) or 1), 1), FLOOD_WAIT_CAP)
            if attempt >= attempts:
                raise
            logger.warning("حدّ إرسال من تيليجرام إلى %s: انتظار %d ثانية (محاولة %d من %d)",
                           chat_id, wait_override, attempt, attempts)
        except (TimedOut, NetworkError) as exc:
            if attempt >= attempts:
                raise
            logger.warning("تعذر الإرسال إلى %s (محاولة %d من %d): %s — إعادة المحاولة بعد %d ثانية",
                           chat_id, attempt, attempts, exc, delays[attempt - 1])


async def send_reminder(context: ContextTypes.DEFAULT_TYPE):
    """المهمة الدورية: ترسل الذكر المناسب لنمط المحادثة حسب مدتها، مع احترام الإيقاف المؤقت ووقت النوم.
    عند TimedOut/NetworkError أو حدّ تيليجرام تعيد المحاولة حتى 3 محاولات (2 ثم 5 ثوانٍ أو مهلة تيليجرام).
    Forbidden وBadRequest يُعالجان فوراً بلا إعادة (BadRequest صنف فرعي من NetworkError، ويُستثنى صريحاً)."""
    chat_id = context.job.chat_id
    if store.is_paused(chat_id):
        logger.info("تخطّي التذكير إلى %s: الإيقاف المؤقت مفعّل (paused)", chat_id)
        return  # الإيقاف المؤقت: لا شيء يُرسل حتى الضغط على «استئناف التذكير»
    if sleep_active(chat_id):
        logger.info("تخطّي التذكير إلى %s: وقت النوم (sleep)", chat_id)
        return  # وقت النوم: لا إرسال من 11 ليلاً إلى 6 صباحاً بتوقيت المحادثة
    text = reminder_text(chat_id)
    try:
        await send_with_retries(lambda: context.bot.send_message(chat_id=chat_id, text=text), chat_id)
    except RetryAfter:
        logger.warning("تعذّر الإرسال إلى %s بسبب حدّ تيليجرام بعد كل المحاولات — سأعيد في الدورة القادمة", chat_id)
        return
    except Forbidden:
        logger.info("البوت محظور أو مُزال من %s — سأوقف التذكير لهذه المحادثة", chat_id)
        forget_chat(context, chat_id)
        return
    except BadRequest as exc:
        lowered = str(exc).lower()
        if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
            logger.info("المحادثة %s لم تعد موجودة — سأوقف التذكير", chat_id)
            forget_chat(context, chat_id)
        else:
            logger.warning("تعذر الإرسال إلى %s: %s", chat_id, exc)
            await note_send_failure(context.bot, chat_id)
        return
    except (TimedOut, NetworkError):
        logger.exception("تعذر الإرسال إلى %s بعد %d محاولات", chat_id, len(RETRY_DELAYS) + 1)
        await note_send_failure(context.bot, chat_id)
        return
    except TelegramError:
        logger.exception("خطأ أثناء الإرسال إلى %s", chat_id)
        await note_send_failure(context.bot, chat_id)
        return
    logger.info("أُرسل التذكير إلى %s في %s", chat_id, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    note_send_ok(chat_id)
    if store.get_mode(chat_id) == MODE_JUM3A:
        store.advance_jum3a(chat_id)  # التالية في التذكير القادم


async def send_daily_prompt(context: ContextTypes.DEFAULT_TYPE):
    """في موعد الصباح أو المساء: رسالة واحدة مع زر «ابدأ الأذكار» (لا تُرسل الأذكار دفعة واحدة)."""
    chat_id = context.job.chat_id
    kind = context.job.data
    if kind not in DAILY_KINDS:
        return
    cfg = store.get_daily(chat_id, kind)
    if not cfg["on"] or store.is_paused(chat_id):
        return
    if chat_type_of(chat_id) == "channel":      # مسار القنوات المستقل: صورة + تعليق + تسجيل، بلا أزرار
        try:
            await send_channel_daily(context.bot, chat_id, kind)
        except Forbidden:
            forget_chat(context, chat_id)
        except BadRequest as exc:
            lowered = str(exc).lower()
            if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
                forget_chat(context, chat_id)
            else:
                logger.warning("تعذر إرسال أذكار القناة %s إلى %s: %s", kind, chat_id, exc)
        except TelegramError:
            logger.exception("خطأ أثناء إرسال أذكار القناة %s إلى %s", kind, chat_id)
        return
    if not load_daily_items(kind):
        return
    title, icon = DAILY_KINDS[kind][1], DAILY_KINDS[kind][2]
    rows = [[InlineKeyboardButton("ابدأ الأذكار", callback_data=f"dz:{kind}:go:0")],
            [InlineKeyboardButton("⏹ إيقاف هذا التذكير", callback_data=f"dz:{kind}:off"),
             InlineKeyboardButton("🕒 تعديل الوقت", callback_data=f"dz:{kind}:time")]]
    text = f"{icon} حان وقت {title}"
    if not store.has_own_tz(chat_id):
        rows.append([InlineKeyboardButton("🌍 تغيير الدولة", callback_data=f"dz:{kind}:zone")])
        text += f"\n(الوقت بتوقيت {DEFAULT_TZ_SPEC['label']}، ويمكنك تغيير الدولة)"
    rows.append([InlineKeyboardButton("⚙️ إعدادات أذكار الصباح والمساء", callback_data="menu:daily")])
    media_on = store.daily_media(chat_id)
    rows.insert(len(rows) - 1, [InlineKeyboardButton("🔕 إزالة الصورة والتسجيل" if media_on else "🔔 إعادة الصورة والتسجيل",
                                                      callback_data="dz:media:" + ("off" if media_on else "on"))])
    markup = InlineKeyboardMarkup(rows)
    photo = owner_store.fast_photo("d:" + kind) if media_on else None
    try:
        sent_photo = False
        if photo:
            try:
                if len(text) <= 1024:
                    await safe_send(lambda: context.bot.send_photo(chat_id=chat_id, photo=photo["file_id"], caption=text, reply_markup=markup))
                    sent_photo = True
                else:
                    await safe_send(lambda: context.bot.send_photo(chat_id=chat_id, photo=photo["file_id"]))
            except Forbidden:
                raise
            except TelegramError as exc:
                logger.warning("تعذّر إرسال صورة %s إلى %s: %s", title, chat_id, sanitize(exc))
                notify_owner_later(context.bot, f"⚠️ تعذّر إرسال صورة {title}، أُرسل النص وحده. قد يلزم رفعها من جديد.", key=f"dailyimg:{kind}", gap=3600)
        if not sent_photo:
            await safe_send(lambda: context.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup))
        entry = owner_store.audio(kind) if media_on else None
        if entry:
            try:
                await safe_send(lambda: send_media_by_id(context.bot, chat_id, entry))
            except Forbidden:
                raise
            except TelegramError as exc:
                logger.warning("تعذّر إرسال تسجيل %s إلى %s: %s", title, chat_id, sanitize(exc))
                notify_owner_later(context.bot, f"⚠️ تعذّر إرسال تسجيل {title} تلقائياً. قد يلزم رفعه من جديد.", key=f"dailyaud:{kind}", gap=3600)
    except Forbidden:
        forget_chat(context, chat_id)
    except BadRequest as exc:
        lowered = str(exc).lower()
        if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
            forget_chat(context, chat_id)
        else:
            logger.warning("تعذر إرسال %s إلى %s: %s", title, chat_id, exc)
    except TelegramError:
        logger.exception("خطأ أثناء إرسال %s إلى %s", title, chat_id)


async def backup_job(context: ContextTypes.DEFAULT_TYPE):
    path = store.backup_now()
    if path:
        logger.info("نسخة احتياطية جديدة: %s", path)
    if store.last_error:
        await notify_owner(context.bot, f"❌ فشل النسخ الاحتياطي: {store.last_error}", key="backup-fail", gap=6 * 3600)


# ============================== لوحات الأزرار ==============================

def short(text, limit=60):
    """تقصير نص زر الذكر حتى يبقى ضمن حد عرض الزر."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def interval_phrase(minutes):
    """صياغة عربية للمدة: كل دقيقة، كل دقيقتين، كل 5 دقائق، كل 11 دقيقة، كل 100 دقيقة."""
    if minutes == 1:
        return "كل دقيقة"
    if minutes == 2:
        return "كل دقيقتين"
    unit = "دقائق" if 3 <= (minutes % 100) <= 10 else "دقيقة"
    return f"كل {minutes} {unit}"


def main_menu_keyboard(chat_id):
    """القائمة الرئيسية: الوضعان + اختيار ذكر محدد + وقت النوم + الإيقاف المؤقت/الاستئناف."""
    pause_label = "▶️ استئناف التذكير" if store.is_paused(chat_id) else "⏸️ إيقاف مؤقت"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("وضع الجمعة", callback_data="menu:jum3a"),
            InlineKeyboardButton("الوضع العادي", callback_data="menu:normal"),
        ],
        [InlineKeyboardButton("اختيار ذكر محدد", callback_data="menu:ik")],
        [InlineKeyboardButton("⏱️ مدة التذكير", callback_data="menu:int")],
        [InlineKeyboardButton("وقت النوم😴", callback_data="menu:sleep")],
        [InlineKeyboardButton("أذكار الصباح والمساء 🌅🌙", callback_data="menu:daily")],
        [InlineKeyboardButton("تذكير الصيام 🌙🌕", callback_data="menu:fast")],
        [InlineKeyboardButton("✉️ راسل المالك", callback_data="menu:msg")],
    ] + ([[InlineKeyboardButton(
        "👥 الإعدادات لجميع الأعضاء: مفعّلة (المشرف يوقفها)" if store.open_settings(chat_id) else "👥 السماح لجميع الأعضاء بتعديل الإعدادات",
        callback_data="grp:close" if store.open_settings(chat_id) else "grp:open")]] if store.is_group(chat_id) else []) + [
        [InlineKeyboardButton(pause_label, callback_data="pz:toggle")],
    ] + ([[InlineKeyboardButton("📢 إعدادات القنوات", callback_data="ch:list")]]
         if channels_for_user(chat_id) else []))


def adhkar_keyboard():
    """قائمة الأذكار المتاحة في /ikhtiyar — كل ذكر زر."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(short(dhikr), callback_data=f"ik:a:{i}")]
        for i, dhikr in enumerate(ADHKAR)
    ])


def interval_keyboard(index):
    """اختيار مدة تكرار الذكر المحدد: 5 أو 10 أو 30 دقيقة."""
    rows = [[InlineKeyboardButton(interval_phrase(m), callback_data=f"ik:i:{index}:{m}")] for m in INTERVAL_CHOICES]
    rows.append([InlineKeyboardButton("مدة أخرى ✍️", callback_data=f"ik:c:{index}")])
    return InlineKeyboardMarkup(rows)


def sleep_menu_keyboard():
    """قائمة وقت النوم: تفعيل أو تعطيل."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("تفعيل ✅", callback_data="sl:pick")],
        [InlineKeyboardButton("تحديد ساعات النوم ✍️", callback_data="sl:win")],
        [InlineKeyboardButton("تعطيل ❌", callback_data="sl:off")],
    ])


def country_keyboard(prefix, manual_cb=None):
    """زر لكل دولة وبجانبه GMT، زران في كل صف، وزر «GMT يدوي». callback_data = prefix:رقم_الدولة"""
    buttons = []
    for i, (name, std, _zone) in enumerate(COUNTRIES):
        label = f"{name} {gmt_text(std)}"
        if name in AUTO_NOTE:
            label += " " + AUTO_NOTE[name]
        buttons.append(InlineKeyboardButton(label, callback_data=f"{prefix}:{i}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if manual_cb:
        rows.append([InlineKeyboardButton("GMT يدوي ✍️", callback_data=manual_cb)])
    return InlineKeyboardMarkup(rows)


def sleep_tz_keyboard():
    """قائمة الدول لوقت النوم."""
    return country_keyboard("sl:c", "sl:man")


def interval_menu_keyboard():
    presets = [InlineKeyboardButton(str(m) if m == 1 else interval_phrase(m).replace("كل ", ""), callback_data=f"int:set:{m}") for m in (1, 5, 10, 30, 60)]
    return InlineKeyboardMarkup([presets[:3], presets[3:], [InlineKeyboardButton("اكتب عدد الدقائق ✍️", callback_data="int:custom")]])


def daily_menu_keyboard(chat_id):
    rows = []
    for kind, (_, title, icon) in DAILY_KINDS.items():
        state = daily_time_line(chat_id, kind, off_text="غير مفعّل")   # نفس السطر، بلغة الخاص
        rows.append([InlineKeyboardButton(f"{icon} {title}: {state}", callback_data=f"dz:{kind}:menu")])
    media_on = store.daily_media(chat_id)
    rows.append([InlineKeyboardButton("🎧🖼️ الصورة والتسجيل مع الأذكار: " + ("مفعّلان (اضغط للإلغاء)" if media_on else "ملغيان (اضغط للتفعيل)"),
                                      callback_data="dz:media:" + ("off" if media_on else "on"))])
    return InlineKeyboardMarkup(rows)


def fast_menu_keyboard(chat_id):
    rows = []
    for kind, (title, icon) in FAST_KINDS.items():
        state = fast_kind_line(chat_id, kind)
        rows.append([InlineKeyboardButton(f"{icon} {title}: {state}", callback_data=f"fs:{kind}:menu")])
    imgs = store.fast_images(chat_id)
    rows.append([InlineKeyboardButton("🖼️ الصور مع التذكير: " + ("مفعّلة (اضغط للإلغاء)" if imgs else "ملغاة (اضغط للتفعيل)"),
                                      callback_data="fs:img:" + ("off" if imgs else "on"))])
    return InlineKeyboardMarkup(rows)


def fast_kind_keyboard(chat_id, kind):
    cfg = store.get_fast(chat_id, kind)
    toggle = ("تعطيل ❌", f"fs:{kind}:off") if cfg["on"] else ("تفعيل ✅", f"fs:{kind}:on")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(toggle[0], callback_data=toggle[1])],
        [InlineKeyboardButton("تغيير الوقت 🕒", callback_data=f"fs:{kind}:time"),
         InlineKeyboardButton("تغيير الدولة 🌍", callback_data=f"fs:{kind}:zone")],
    ] + ([[InlineKeyboardButton("◀️ تقديم يوم (أبكر)", callback_data="fs:w:adj:up"),
           InlineKeyboardButton("تأخير يوم (أبعد) ▶️", callback_data="fs:w:adj:dn")]] if kind == "w" else []) + [
        [InlineKeyboardButton("رجوع", callback_data="menu:fast")],
    ])


def fast_time_keyboard(kind):
    presets = [InlineKeyboardButton(t, callback_data=f"fs:{kind}:t:{t.replace(':', '')}") for t in FAST_PRESETS]
    return InlineKeyboardMarkup([presets[:2], presets[2:], [InlineKeyboardButton("وقت آخر ✍️", callback_data=f"fs:{kind}:custom")]])


def fast_status_text(chat_id, kind):
    title, icon = FAST_KINDS[kind]
    cfg = store.get_fast(chat_id, kind)
    tz = store.get_daily_tz(chat_id)
    lines = [f"{icon} تذكير صيام {title}",
             f"الحالة: مفعّل، يصل مساء اليوم السابق للصيام الساعة {cfg['time']}" if cfg["on"] else "الحالة: غير مفعّل",
             f"الدولة: {tz[1]}" if tz else "الدولة: لم تُحدَّد بعد"]
    if kind == "w":
        adj = store.hijri_adj(chat_id)
        lines.append("يُحسب بالتقويم الهجري (أم القرى)، وقد يختلف يوماً عن رؤية الهلال في بلدك.")
        lines.append("تعديل التاريخ: " + {0: "بلا تعديل", 1: "مقدَّم يوماً (أبكر)", -1: "مؤخَّر يوماً (أبعد)"}[adj])
    lines.append("يمكنك تغيير الوقت حتى قبل فجر يوم الصيام (اكتب وقتاً بين 00:00 و04:59 ليصل قبل الفجر).")
    return "\n".join(lines)


def audio_row(kind):
    """زر الاستماع للتسجيل الكامل عند الطلب: يظهر فقط إن أضاف المالك تسجيلاً لهذا القسم."""
    if owner_store.audio(kind):
        return [[InlineKeyboardButton("🎧 استمع للتسجيل كاملاً", callback_data=f"dz:{kind}:aud")]]
    return []


def daily_kind_keyboard(chat_id, kind):
    cfg = store.get_daily(chat_id, kind)
    toggle = ("تعطيل ❌", f"dz:{kind}:off") if cfg["on"] else ("تفعيل ✅", f"dz:{kind}:on")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(toggle[0], callback_data=toggle[1])],
        [InlineKeyboardButton("تغيير الوقت 🕒", callback_data=f"dz:{kind}:time"),
         InlineKeyboardButton("تغيير الدولة 🌍", callback_data=f"dz:{kind}:zone")],
        [InlineKeyboardButton("افتحها الآن 📖", callback_data=f"dz:{kind}:open")],
    ] + audio_row(kind) + [
        [InlineKeyboardButton("رجوع", callback_data="menu:daily")],
    ])


def daily_time_keyboard(kind, chat_id=None):
    presets = [InlineKeyboardButton(t, callback_data=f"dz:{kind}:t:{t.replace(':', '')}") for t in DAILY_PRESETS[kind]]
    top = []
    if kind == "m" and chat_id is not None and capital_for_spec(store.get_tz_spec(chat_id, "daily")):
        top = [[InlineKeyboardButton("🕌 بعد أذان العصر بساعة (تلقائي)", callback_data="dz:m:t:asr")]]
    return InlineKeyboardMarkup(top + [
        presets[:2], presets[2:],
        [InlineKeyboardButton("وقت آخر ✍️", callback_data=f"dz:{kind}:custom")],
    ])


def sleep_tz_label(offset):
    """النص الكامل لتوقيت GMT (للإعدادات القديمة المحفوظة بالفرق فقط)."""
    for entry in SLEEP_TIMEZONES:
        if entry[0] == offset:
            return " ".join(entry[1:])
    return f"GMT+{offset}"


async def send_welcome(bot, chat_id, text=None, preview=False):
    """رسالة الترحيب عند /start وأول استخدام: الصورة مرفقة بالنص + القائمة الرئيسية بالأزرار.
    الصورة: معرّف رفعه المالك أولاً، ثم الملف المحلي، ثم النص وحده. text/preview لمعاينة المالك."""
    if chat_type_of(chat_id) == "channel":      # القناة: لا ترحيب ولا أزرار ولا أوامر — تعريف المالك يصل على الخاص وحده
        logger.info("تخطّي رسالة الترحيب داخل القناة %s: لا رسائل تعريف في القناة", chat_id)
        return
    markup = main_menu_keyboard(chat_id)
    message = text if text is not None else current_start_text()
    caption = message if len(message) <= 1024 else None
    candidates = []
    saved = owner_store.start_photo()
    if saved:
        candidates.append(("id", saved["file_id"]))
    if os.path.exists(IMAGE_FILE):
        candidates.append(("file", IMAGE_FILE))
    for kind, ref in candidates:
        try:
            if kind == "id":
                await bot.send_photo(chat_id=chat_id, photo=ref, caption=caption, reply_markup=markup)
            else:
                with open(ref, "rb") as photo:
                    await bot.send_photo(chat_id=chat_id, photo=photo, caption=caption, reply_markup=markup)
            if caption is None:  # حد التلجرام للنص المرفق بالصورة — نرسل الشرح رسالة منفصلة
                await bot.send_message(chat_id=chat_id, text=message, reply_markup=markup)
            return
        except TelegramError as exc:
            logger.warning("تعذر إرسال صورة الترحيب (%s) إلى %s — %s", kind, chat_id, sanitize(exc))
            if kind == "id" and not preview:
                notify_owner_later(bot, "⚠️ تعذّر إرسال صورة البداية المحفوظة من حسابك، استُعملت الصورة المحلية أو النص. قد يلزم رفعها من جديد.", key="photo-id", gap=3600)
    await bot.send_message(chat_id=chat_id, text=message, reply_markup=markup)


# ============================== لوحة المالك ==============================
# كل ما في هذا القسم للمالك وحده: خاص + معرّفه الرقمي. غيره يُتجاهل بصمت ويكمل سلوكه المعتاد.

OWNER_BACKUP_KEEP = 10
PENDING_SECONDS = 30 * 60
BACKUP_NAME_RE = re.compile(r"^chats_data-\d{8}-\d{6}-[0-9a-f]{6}\.json$")
_TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{20,}")


def sanitize(text):
    """يخفي أي توكن من نص قبل إرساله أو تسجيله."""
    text = _TOKEN_RE.sub("***", str(text))
    if BOT_TOKEN:
        text = text.replace(BOT_TOKEN, "***")
    return text


def is_owner(update):
    user, chat = update.effective_user, update.effective_chat
    return bool(OWNER_ID and user and chat and chat.type == "private" and user.id == OWNER_ID)


def _atomic_write(path, text):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".own_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def snapshot_file(path, prefix):
    """نسخة من ملف موجود قبل تغييره (في مجلد owner_backups) مع الاحتفاظ بآخر 10."""
    if not os.path.exists(path):
        return None
    os.makedirs(OWNER_BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(OWNER_BACKUP_DIR, f"{prefix}-{stamp}.json")
    n = 1
    while os.path.exists(target):
        n += 1
        target = os.path.join(OWNER_BACKUP_DIR, f"{prefix}-{stamp}-{n}.json")
    with open(path, "rb") as src, open(target, "wb") as dst:
        dst.write(src.read())
    olds = sorted(n for n in os.listdir(OWNER_BACKUP_DIR) if n.startswith(prefix + "-"))
    for old in olds[:-OWNER_BACKUP_KEEP]:
        try:
            os.remove(os.path.join(OWNER_BACKUP_DIR, old))
        except OSError:
            pass
    return target


class OwnerSettings:
    """ما يحدده المالك من داخل البوت: معرّف صورة البداية، تسجيلا الصباح والمساء، ونص رسالة البداية المعدّل."""

    def __init__(self, path):
        self.path = path
        self.last_error = None
        self.data = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            raise ValueError("بنية غير صحيحة")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            logger.warning("ملف إعدادات المالك تالف — سأحفظه كما هو وأبدأ بإعدادات فارغة")
            try:
                os.replace(self.path, f"{self.path}.corrupt-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
            except OSError:
                pass
            return {}

    def save(self):
        try:
            snapshot_file(self.path, "owner_settings")
            _atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2, sort_keys=True))
            self.last_error = None
            return True
        except OSError as exc:
            self.last_error = str(exc)
            logger.exception("فشل حفظ إعدادات المالك")
            return False

    def start_photo(self):
        v = self.data.get("start_photo")
        return v if isinstance(v, dict) and isinstance(v.get("file_id"), str) and v["file_id"] else None

    def set_start_photo(self, file_id, unique_id=""):
        self.data["start_photo"] = {"file_id": file_id, "unique_id": unique_id}
        return self.save()

    def audio(self, kind):
        v = (self.data.get("audio") or {}).get(kind)
        ok = isinstance(v, dict) and isinstance(v.get("file_id"), str) and v["file_id"] and v.get("type") in ("voice", "audio")
        return v if ok else None

    def set_audio(self, kind, file_id, ftype, unique_id="", duration=None):
        self.data.setdefault("audio", {})[kind] = {"file_id": file_id, "type": ftype, "unique_id": unique_id, "duration": duration}
        return self.save()

    def fast_photo(self, kind):
        v = (self.data.get("fast_photo") or {}).get(kind)
        return v if isinstance(v, dict) and isinstance(v.get("file_id"), str) and v["file_id"] else None

    def set_fast_photo(self, kind, file_id, unique_id=""):
        self.data.setdefault("fast_photo", {})[kind] = {"file_id": file_id, "unique_id": unique_id}
        return self.save()

    def start_text(self):
        v = self.data.get("start_text")
        return v if isinstance(v, str) and v.strip() else None

    def set_start_text(self, text):
        if text is None:
            self.data.pop("start_text", None)
        else:
            self.data["start_text"] = text
        return self.save()


owner_store = OwnerSettings(OWNER_FILE)


# ---------- رسائل المستخدمين إلى المالك ----------
INBOX_CAP = 200            # آخر 200 رسالة محفوظة، الأقدم يُحذف
INBOX_MAP_CAP = 600        # روابط «رد المالك → المستخدم»
INBOX_PAGE = 8
INBOX_LIMIT_N, INBOX_LIMIT_SECONDS = 5, 600   # حد كل مستخدم: 5 رسائل لكل 10 دقائق تصل للمالك


class UserInbox:
    """يحفظ رسائل المستخدمين الخاصة (الاسم والمعرّف والنوع والنص والوقت) وربط رسائل المالك المحوّلة بأصحابها."""

    def __init__(self, path):
        self.path = path
        self.messages = []
        self.reply_map = {}
        self.recent = {}   # user_id -> [monotonic times]
        self.notified = set()
        self.last_error = None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("messages"), list):
                self.messages = data["messages"][-INBOX_CAP:]
            if isinstance(data.get("map"), dict):
                self.reply_map = {str(k): int(v) for k, v in data["map"].items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError):
            logger.exception("تعذّرت قراءة ملف رسائل المستخدمين")

    def save(self):
        try:
            _atomic_write(self.path, json.dumps({"messages": self.messages, "map": self.reply_map}, ensure_ascii=False))
            self.last_error = None
        except OSError as exc:
            self.last_error = str(exc)
            logger.exception("فشل حفظ رسائل المستخدمين")

    def allow(self, user_id):
        """حد المعدل: يعيد True إن كان للرسالة أن تُحوَّل للمالك الآن."""
        now = time.monotonic()
        times = [t for t in self.recent.get(user_id, []) if now - t < INBOX_LIMIT_SECONDS]
        ok = len(times) < INBOX_LIMIT_N
        if ok:
            times.append(now)
        self.recent[user_id] = times
        return ok

    def add(self, user_id, name, username, kind, text, forwarded):
        self.messages.append({
            "id": user_id, "name": name, "username": username, "kind": kind,
            "text": text[:500], "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), "fwd": forwarded,
        })
        del self.messages[:-INBOX_CAP]
        self.save()

    def link(self, owner_msg_ids, user_id):
        for mid in owner_msg_ids:
            self.reply_map[str(mid)] = user_id
        for k in list(self.reply_map)[:-INBOX_MAP_CAP]:
            self.reply_map.pop(k, None)
        self.save()


inbox = UserInbox(INBOX_FILE)


def message_kind(message):
    for attr, label in (("photo", "صورة"), ("voice", "تسجيل صوتي"), ("audio", "مقطع صوتي"), ("video", "فيديو"),
                        ("video_note", "فيديو دائري"), ("document", "ملف"), ("sticker", "ملصق"), ("animation", "صورة متحركة"),
                        ("location", "موقع"), ("contact", "جهة اتصال"), ("poll", "استطلاع")):
        if getattr(message, attr, None):
            return label
    return "نص"


async def relay_user_message(update, context, note=None):
    """رسالة المستخدم بعد ضغطه «راسل المالك» فقط: تُحفظ وتُحوَّل للمالك مع اسم المرسل ومعرّفه، ثم شكر قصير.
    تقبل نصاً أو مرفقاً (صورة/فيديو/ملف/صوت) بنص أو بدونه. رد المالك يعود إلى المحادثة التي أُرسلت منها."""
    message, user, bot = update.effective_message, update.effective_user, context.bot
    chat = update.effective_chat
    if message is None or user is None or chat is None or not OWNER_ID:
        return
    in_group = chat.type != "private"
    kind = message_kind(message)
    text = message.text or message.caption or ""
    username = user.username or ""
    allowed = inbox.allow(user.id)
    where = (f" في المجموعة «{sanitize(chat.title or '')}»" if in_group
             else (f" بخصوص {sanitize(note)}" if note else ""))
    inbox.add(user.id, user.full_name + where, username, kind, text, allowed)
    if not allowed:
        if user.id not in inbox.notified:   # إشعار الانتظار مرة واحدة فقط
            inbox.notified.add(user.id)
            try:
                await bot.send_message(chat.id, "وصلتنا رسائلك. يرجى الانتظار قليلاً قبل إرسال المزيد.")
            except TelegramError:
                pass
        return
    inbox.notified.discard(user.id)
    header = (f"📩 رسالة من {sanitize(user.full_name)}" + (f" (@{username})" if username else "") + where
              + f"\nالمعرّف: {user.id}\nالنوع: {kind}\nللرد: اضغط رد على هذه الرسالة أو على نسختها"
              + (" (يصل ردّك إلى المجموعة)." if in_group else "."))
    try:
        head = await bot.send_message(OWNER_ID, header)
        copy = await bot.copy_message(OWNER_ID, message.chat_id, message.message_id, reply_to_message_id=head.message_id)
        inbox.link([head.message_id, copy.message_id], chat.id)
    except TelegramError:
        logger.exception("تعذّر تحويل رسالة مستخدم إلى المالك")
        return
    if len(inbox.recent.get(user.id, [])) == 1:   # الشكر مرة واحدة في كل نافذة حد المعدل
        try:
            await bot.send_message(chat.id, "وصلت رسالتك، شكراً لتواصلك.")
        except TelegramError:
            pass


OWNER_MSG_PROMPT = (
    "✉️ أرسل الآن رسالتك إلى المالك: نصاً، أو صورة أو فيديو أو ملفاً أو تسجيلاً صوتياً مع نص أو بدونه.\n"
    "الرسائل العادية الأخرى لا تُرسل ولا تُحفظ، فقط ما تكتبه بعد هذا الزر."
)
OWNER_MSG_SECONDS = 10 * 60


async def start_owner_message(chat, context, user, note=None):
    """بعد زر «راسل المالك»: ننتظر رسالة واحدة من هذا المستخدم (في المجموعة: ردّ مشرف على رسالة البوت).
    note: موضوع الرسالة (مثل اسم قناة) يُذكر للمالك مع الرسالة، ولا يغيّر شيئاً في مسار الخاص."""
    text = OWNER_MSG_PROMPT + ("\nفي المجموعة: أرسلها ردًا على هذه الرسالة." if chat.type != "private" else "")
    if note:
        text += f"\nسأذكر للمالك أنها بخصوص {note}."
    sent = await context.bot.send_message(
        chat.id, text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="msg:cancel")]]))
    pend = context.application.bot_data.setdefault("await_owner_msg", {})
    pend[(chat.id, user.id)] = {"expires": time.monotonic() + OWNER_MSG_SECONDS, "prompt_id": sent.message_id,
                                "note": note}


async def collect_owner_message(update, context):
    """إن كان المرسل ضغط «راسل المالك» قبل قليل فهذه رسالته: تُحوَّل وتُحفظ. وإلا False ولا يُرسل ولا يُحفظ شيء."""
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if chat is None or user is None or message is None:
        return False
    pend = context.application.bot_data.get("await_owner_msg", {})
    state = pend.get((chat.id, user.id))
    if not state:
        return False
    if time.monotonic() > state["expires"]:
        pend.pop((chat.id, user.id), None)
        return False
    if chat.type != "private":
        reply = message.reply_to_message
        if reply is None or reply.message_id != state["prompt_id"]:
            return False
        if not await is_chat_admin(update, context):
            return False
    if getattr(message, "media_group_id", None):
        return False   # الألبومات غير مدعومة: تُتجاهل دون حفظ
    note = state.get("note")
    pend.pop((chat.id, user.id), None)
    await relay_user_message(update, context, note=note)
    return True


async def owner_reply_to_user(update, context):
    """رد المالك على رسالة محوّلة: تُنسخ إلى صاحبها. يعيد True إن عولج."""
    message = update.effective_message
    target = message.reply_to_message if message else None
    if target is None:
        return False
    user_id = inbox.reply_map.get(str(target.message_id))
    if user_id is None:
        return False
    try:
        await context.bot.copy_message(user_id, message.chat_id, message.message_id)
        await context.bot.send_message(OWNER_ID, "✅ أُرسل ردّك.", reply_to_message_id=message.message_id)
    except TelegramError as exc:
        await context.bot.send_message(OWNER_ID, f"❌ تعذّر إرسال الرد: {sanitize(exc)}")
    return True


async def run_broadcast(bot, source):
    """إرسال رسالة المالك إلى كل المحادثات المسجلة بوتيرة هادئة، ثم تقرير بالنتيجة.
    source: نص، أو {"chat": معرّف محادثة المالك, "mid": رقم رسالته} فتُنسخ كما هي (نص أو صورة أو فيديو أو ملف... مع تعليقها أو بدونه)."""
    targets = [k for k in list(store.chats) if k != str(OWNER_ID) and as_chat_id(k) is not None]
    ok, failed = 0, []
    for k in targets:
        try:
            if isinstance(source, dict):
                await bot.copy_message(int(k), source["chat"], source["mid"])
            else:
                await bot.send_message(int(k), source)
            ok += 1
        except TelegramError as exc:
            failed.append(f"{chat_label(k)}: {sanitize(exc)[:60]}")
        await asyncio.sleep(0.2)
    report = f"📢 انتهى الإرسال: وصلت إلى {ok} من {len(targets)} محادثة."
    if failed:
        report += f"\nتعذّر الإرسال إلى {len(failed)}:\n" + "\n".join(failed[:15])
    await notify_owner(bot, report)


# ============================== مراسلة المشرفين (لوحة المالك) ==============================
SUP_PAGE = 8
GROUP_ADMIN_TTL = 30.0          # ثوانٍ: لا نعيد قراءة مشرفي المجموعات عند كل تنقّل بين الصفحات
_group_admins = {}              # {user_id: {...}} مشرفو المجموعات الذين لهم محادثة خاصة مع البوت
_group_admins_at = 0.0


def additions_entries():
    """قراءة سجل bot_additions.json (من أضاف البوت) كقائمة، أو [] عند أي خلل."""
    try:
        with open(ADDITIONS_FILE, "r", encoding="utf-8") as f:
            entries = json.load(f)
        return entries if isinstance(entries, list) else []
    except Exception:
        return []


def groups_for_scan():
    """المجموعات المعروفة للبوت: من chats_data.json ومن سجل الإضافات."""
    out = {}
    for cid, info in (store.chats or {}).items():
        if (info or {}).get("type") in ("group", "supergroup"):
            try:
                out[int(cid)] = (info or {}).get("title") or ""
            except (TypeError, ValueError):
                continue
    for entry in additions_entries():
        if entry.get("chat_type") in ("group", "supergroup"):
            try:
                out.setdefault(int(entry.get("chat_id")), entry.get("chat_title") or "")
            except (TypeError, ValueError):
                continue
    return out


async def refresh_group_admins(bot, force=False, timeout=6.0):
    """يقرأ مشرفي كل مجموعة عبر getChatAdministrators ويحفظ من لهم محادثة خاصة مع البوت.

    يُستثنى البوتات والمشرف المخفي (is_anonymous) فقط. ومن ليس له محادثة خاصة يبقى ظاهراً في القائمة
    بحالة ❌ «لم يبدأ البوت» ولا يُخفى. لا يرسل شيئاً ولا يغيّر أي بيانات على القرص.
    """
    global _group_admins, _group_admins_at
    now = time.time()
    if not force and _group_admins_at and (now - _group_admins_at) < GROUP_ADMIN_TTL:
        return _group_admins
    groups = groups_for_scan()

    async def scan(cid, title):
        try:
            members = await asyncio.wait_for(bot.get_chat_administrators(chat_id=cid), timeout=timeout)
        except Exception as exc:   # noqa: BLE001 - مجموعة ميتة أو بلا صلاحية: تُتجاهل ولا تُفشل اللوحة
            logger.warning("تعذر قراءة مشرفي %s: %s", cid, sanitize(exc))
            return []
        found = []
        for member in members or []:
            user = getattr(member, "user", None)
            if user is None or getattr(user, "is_bot", False):
                continue
            if getattr(member, "is_anonymous", False):   # مشرف مخفي: لا يُدرج
                continue
            name = (getattr(user, "full_name", None) or getattr(user, "first_name", "") or "").strip()
            found.append({"id": int(user.id), "name": name,
                          "username": (getattr(user, "username", "") or "").strip(),
                          "chat_type": "group", "chat_title": title, "chat_id": cid})
        return found

    results = await asyncio.gather(*[scan(cid, title) for cid, title in groups.items()]) if groups else []
    merged = {}
    for rows in results:
        for row in rows:
            merged.setdefault(row["id"], row)
    _group_admins = merged
    _group_admins_at = time.time()
    return _group_admins


def supervisor_label(item):
    """نص قصير: الاسم @اسم المستخدم (المعرّف) — عنوان المحادثة."""
    name = (item.get("name") or "").strip()
    if item.get("username"):
        name = (name + f" @{item['username']}").strip()
    label = f"{name} ({item['id']})" if name else f"المعرّف {item['id']}"
    if item.get("chat_title"):
        label += f" — {item['chat_title']}"
    return label


def supervisor_status(item):
    """حالة النشر في محادثة هذا المشرف: من perm_alerts المحفوظ أو من عدّاد الأخطاء الحالي."""
    cid = item.get("chat_id")
    alerts = _load_json_dict(PERM_ALERTS_FILE)
    entry = _alert_entry(alerts, cid) if cid is not None else {}
    if entry.get("reason"):
        why = ("البوت بلا صلاحية «نشر الرسائل»" if entry["reason"] == "post"
               else "البوت بلا صلاحية الإرسال")
        status = f"⚠️ لا تعمل — {why}"
        if entry.get("muted"):
            status += " (التنبيه موقوف)"
        return status
    streak = _fail_streak.get(int(cid)) if cid is not None else 0
    if streak:
        return f"⚠️ أخطاء متكررة الآن ({ar_num(streak)} متتالية)"
    if not has_private_chat(item["id"]):
        return "❌ لا يمكن مراسلته على الخاص (لم يبدأ البوت)"
    return "✅ تعمل"


def supervisors_list():
    """قائمة موحّدة لمشرفي القنوات والمجموعات ومن أضاف البوت، بلا تكرار بالمعرّف."""
    seen = {}

    def add(uid, name, username, chat_type, chat_title, chat_id=None):
        try:
            uid = int(uid or 0)
        except (TypeError, ValueError):
            return
        if not uid or uid in seen:
            return
        try:
            chat_id = int(chat_id) if chat_id is not None else None
        except (TypeError, ValueError):
            chat_id = None
        seen[uid] = {"id": uid, "name": (name or "").strip(), "username": (username or "").strip(),
                     "chat_type": chat_type or "", "chat_title": chat_title or "", "chat_id": chat_id}

    for cid, info in channels_registry().items():
        add(info.get("creator_id"), info.get("creator_name"), info.get("creator_username"),
            info.get("chat_type") or "channel", info.get("title"), cid)
    for entry in additions_entries():
        added = entry.get("added_by") or {}
        add(added.get("id"), added.get("first_name"), added.get("username"),
            entry.get("chat_type"), entry.get("chat_title"), entry.get("chat_id"))
    for row in list(_group_admins.values()):    # مشرفو المجموعات الذين لهم محادثة خاصة مع البوت
        add(row.get("id"), row.get("name"), row.get("username"),
            row.get("chat_type") or "group", row.get("chat_title"), row.get("chat_id"))
    return sorted(seen.values(), key=lambda x: (x["name"], x["id"]))


def supervisors_page_text(page):
    items = supervisors_list()
    pages = max(1, (len(items) + SUP_PAGE - 1) // SUP_PAGE)
    page = max(0, min(page, pages - 1))
    chunk = items[page * SUP_PAGE:(page + 1) * SUP_PAGE]
    lines = [f"📣 مشرفو القنوات والمجموعات ومن أضاف البوت — {len(items)} شخصاً (صفحة {page + 1}/{pages}):"]
    for it in chunk:
        kind = {"channel": "قناة", "group": "مجموعة", "supergroup": "مجموعة"}.get(it["chat_type"], it["chat_type"] or "—")
        who = (it.get("name") or "").strip() or "بلا اسم"
        if it.get("username"):
            who += f" @{it['username']}"
        lines.append(f"\n• {who} — المعرّف {it['id']}")
        lines.append(f"   {kind} «{it.get('chat_title') or '—'}» — {supervisor_status(it)}")
    if not items:
        lines = ["لا مشرفين مسجّلين بعد."]
    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"ow:su1:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("التالي ➡️", callback_data=f"ow:su1:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🔄 تحديث القائمة", callback_data="ow:su5"),
                 InlineKeyboardButton("رجوع", callback_data="ow:sup")])
    return "\n".join(lines)[:4000], InlineKeyboardMarkup(rows)


def supervisors_menu_markup(items_count):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 إرسال إلى واحد من القائمة", callback_data="ow:su1:0")],
        [InlineKeyboardButton("🔢 إرسال إلى معرّف", callback_data="ow:su4")],
        [InlineKeyboardButton(f"📣 إرسال إلى الجميع ({items_count})", callback_data="ow:sua")],
        [InlineKeyboardButton("🔄 تحديث القائمة", callback_data="ow:su5")],
        [InlineKeyboardButton("رجوع", callback_data="ow:home")],
    ])


def supervisor_fail_reason(exc):
    low = str(exc).lower()
    if "blocked" in low:
        return "حظر البوت"
    if "initiate" in low or "chat not found" in low or "user not found" in low or "deactivated" in low:
        return "لم يبدأ البوت أو أوقفه"
    return sanitize(exc)[:60]


SUP_MEDIA_LABELS = {"photo": "صورة", "document": "ملف", "voice": "تسجيل صوتي",
                    "audio": "مقطع صوتي", "video": "فيديو"}


def supervisor_media_from_message(message):
    """المرفق في رسالة المالك: صورة أو ملف أو تسجيل أو فيديو، أو None."""
    if getattr(message, "photo", None):
        best = message.photo[-1]
        return {"kind": "photo", "file_id": best.file_id, "name": ""}
    if getattr(message, "document", None):
        doc = message.document
        return {"kind": "document", "file_id": doc.file_id, "name": doc.file_name or ""}
    if getattr(message, "voice", None):
        return {"kind": "voice", "file_id": message.voice.file_id, "name": ""}
    if getattr(message, "audio", None):
        return {"kind": "audio", "file_id": message.audio.file_id,
                "name": getattr(message.audio, "title", "") or ""}
    if getattr(message, "video", None):
        return {"kind": "video", "file_id": message.video.file_id, "name": ""}
    return None


def supervisor_target_label(target):
    """وصف المستلم كما يظهر في المعاينة."""
    if str(target) == "all":
        return f"الجميع ({len(supervisors_list())} شخصاً)"
    item = next((x for x in supervisors_list() if str(x["id"]) == str(target)), None)
    return supervisor_label(item) if item else str(target)


async def send_supervisor_preview(bot, chat_id, text, target, media=None):
    """معاينة رسالة المشرفين مع المرفق إن وُجد، وأزرار الإرفاق والإرسال والإلغاء."""
    body = f"هذه الرسالة كما ستصل إلى {supervisor_target_label(target)}:\n\n{text}"
    if media:
        label = SUP_MEDIA_LABELS.get(media.get("kind"), "مرفق")
        extra = f" ({media['name']})" if media.get("name") else ""
        body += f"\n\n📎 معها مرفق: {label}{extra}"
    else:
        body += "\n\n(بلا مرفق)"
    rows = [[InlineKeyboardButton("📎 إرفاق صورة أو ملف أو تسجيل", callback_data="ow:su6")],
            [InlineKeyboardButton("✅ إرسال", callback_data="ow:su3:ok"),
             InlineKeyboardButton("إلغاء", callback_data="ow:x")]]
    await bot.send_message(chat_id, body, reply_markup=InlineKeyboardMarkup(rows))


async def send_supervisor_message_to(bot, uid, text, media=None):
    """إرسال رسالة المشرفين إلى محادثة واحدة: الصورة مع تعليقها، والملف/التسجيل برسالة نص منفصلة."""
    if not media:
        await bot.send_message(uid, text)
        return
    kind, file_id = media.get("kind"), media.get("file_id")
    if kind == "photo":
        if len(text) <= 1024:
            await bot.send_photo(uid, file_id, caption=text)
        else:
            await bot.send_photo(uid, file_id)
            await bot.send_message(uid, text)
        return
    await bot.send_message(uid, text)      # النص رسالة منفصلة عن الملف/التسجيل
    if kind == "document":
        await bot.send_document(uid, file_id)
    elif kind == "voice":
        await bot.send_voice(uid, file_id)
    elif kind == "audio":
        await bot.send_audio(uid, file_id)
    elif kind == "video":
        await bot.send_video(uid, file_id)
    else:
        await bot.send_message(uid, "(مرفق غير مدعوم، أُرسل النص وحده.)")


async def take_supervisor_media(update, context):
    """مرفق يرسله المالك أثناء تدفق مراسلة المشرفين: يُضاف إلى الرسالة المعلّقة وتُعاد المعاينة."""
    pend = _pending(context)
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    item = pend.get("sup_msg")
    if not item:
        pend.pop("await_sup_media", None)
        await bot.send_message(chat.id, "لا رسالة معلّقة. ابدأ من «📣 مراسلة المشرفين».")
        return True
    media = supervisor_media_from_message(message)
    if media is None:
        await bot.send_message(chat.id, "هذا النوع غير مدعوم. أرسل صورة أو ملفاً أو تسجيلاً صوتياً، أو اضغط «✅ إرسال» بلا مرفق.")
        return True
    pend.pop("await_sup_media", None)
    _set_pending(context, "sup_msg", text=item.get("text", ""), target=item.get("target"), media=media)
    await send_supervisor_preview(bot, chat.id, item.get("text", ""), item.get("target"), media)
    return True


async def take_supervisor_id(update, context):
    """معرّف رقمي يكتبه المالك: يتحقق منه ثم يطلب نص الرسالة."""
    pend = _pending(context)
    pend.pop("await_sup_id", None)
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    raw = (message.text or "").strip().replace(" ", "")
    try:
        uid = int(raw)
    except (TypeError, ValueError):
        await bot.send_message(chat.id, "هذا ليس معرّفاً رقمياً صحيحاً. أرسل رقماً فقط، مثل 123456789 أو -1001234567890.")
        return True
    try:
        target_chat = await bot.get_chat(uid)
    except TelegramError as exc:
        await bot.send_message(chat.id, f"❌ لا أستطيع الوصول إلى المعرّف {uid}: {sanitize(exc)[:120]}. لم يُرسل شيء.")
        return True
    kind = getattr(target_chat, "type", "?")
    title = getattr(target_chat, "title", None) or getattr(target_chat, "full_name", None) or ""
    if kind != "private":
        await bot.send_message(chat.id, f"⚠️ المعرّف {uid} ليس محادثة خاصة (نوعه: {kind}). لن أرسل رسالة خاصة إليه. لم يُرسل شيء.")
        return True
    _set_pending(context, "await_sup_text", target=uid)
    await bot.send_message(chat.id, f"اكتب الرسالة التي تريد إرسالها إلى المعرّف {uid} ({title}). سأعرضها قبل الإرسال.",
                           reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    return True


async def take_supervisor_message(update, context):
    """نص المالك بعد اختيار المستلم: يُعرض للمعاينة قبل الإرسال."""
    pend = _pending(context)
    target = pend.pop("await_sup_text", {}).get("target")
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    text = (message.text or "").strip()
    if not text or len(text) > 4096:
        await bot.send_message(chat.id, "النص فارغ أو أطول من 4096 حرفاً. لم يُرسل شيء.")
        return True
    _set_pending(context, "sup_msg", text=text, target=target, media=None)
    await send_supervisor_preview(bot, chat.id, text, target)
    return True


async def run_supervisor_send(bot, text, target, media=None):
    """إرسال رسالة المالك إلى مشرف واحد أو إلى الجميع، ثم تقرير بالنتيجة."""
    items = supervisors_list()
    if str(target) == "all":
        targets = items
    else:
        targets = [x for x in items if str(x["id"]) == str(target)]
        if not targets:      # معرّف كتبه المالك ولم يكن في القائمة
            targets = [{"id": int(target), "name": "", "username": "", "chat_type": "", "chat_title": ""}]
    ok, failed = 0, []
    for item in targets:
        try:
            await send_supervisor_message_to(bot, int(item["id"]), text, media)
            ok += 1
        except TelegramError as exc:
            failed.append(f"{supervisor_label(item)}: {supervisor_fail_reason(exc)}")
        await asyncio.sleep(0.2)
    report = f"📣 انتهى الإرسال: وصلت إلى {ok} من {len(targets)}."
    if failed:
        report += f"\nتعذّر الإرسال إلى {len(failed)}:\n" + "\n".join(failed[:15])
    await notify_owner(bot, report)


def inbox_page_text(page):
    total = len(inbox.messages)
    if not total:
        return "لا رسائل من المستخدمين بعد.", 0, 1
    pages = (total + INBOX_PAGE - 1) // INBOX_PAGE
    page = max(0, min(page, pages - 1))
    newest = inbox.messages[::-1][page * INBOX_PAGE:(page + 1) * INBOX_PAGE]
    lines = [f"📩 رسائل المستخدمين (الأحدث أولاً، آخر {INBOX_CAP} فقط) - صفحة {page + 1}/{pages}، المجموع {total}"]
    for m in newest:
        who = sanitize(m.get("name") or "؟") + (f" @{m['username']}" if m.get("username") else "")
        body = sanitize((m.get("text") or "").replace("\n", " "))[:120]
        lines.append(f"\n• {who} | {m['id']} | {m['ts']} UTC\n  {m['kind']}" + (f": {body}" if body else ""))
    return "\n".join(lines)[:4000], page, pages


class Health:
    def __init__(self):
        self.started = datetime.now()
        self.errors = {}
        self.alerts_sent = 0
        self.last_alert = {}


health = Health()


def current_start_text():
    return owner_store.start_text() or START_MESSAGE


async def notify_owner(bot, text, key=None, gap=0):
    """تنبيه للمالك. لا يرفع استثناءً أبداً، ويمنع التكرار المزعج لنفس المفتاح خلال gap ثانية."""
    if not OWNER_ID:
        return False
    now = time.monotonic()
    if key is not None and gap:
        last = health.last_alert.get(key)
        if last is not None and now - last < gap:
            return False
        health.last_alert[key] = now
    try:
        await bot.send_message(chat_id=OWNER_ID, text=sanitize(text)[:4000])
        health.alerts_sent += 1
        return True
    except Exception:   # التنبيه لا يجوز أن يُسقط المعالج الأصلي
        logger.warning("تعذّر إرسال تنبيه للمالك")
        return False


_bg_tasks = set()


def notify_owner_later(bot, text, key=None, gap=0):
    """من دوال غير async: يجدول التنبيه إن كانت حلقة الأحداث تعمل."""
    try:
        task = asyncio.get_running_loop().create_task(notify_owner(bot, text, key, gap))
    except RuntimeError:
        return
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


def chat_label(chat_id, info=None):
    info = info if info is not None else store.chats.get(store.key(chat_id), {})
    kind = {"private": "خاص", "group": "مجموعة", "supergroup": "مجموعة"}.get(info.get("type"), info.get("type") or "؟")
    title = (info.get("title") or "").strip()
    return f"{kind} «{title}» ({chat_id})" if title else f"{kind} ({chat_id})"


# ---------- الإحصاءات والحالة ----------

def stats_text():
    chats = store.chats
    total = len(chats)
    private = sum(1 for v in chats.values() if v.get("type") == "private")
    groups = sum(1 for v in chats.values() if v.get("type") in ("group", "supergroup"))
    other = total - private - groups
    modes = {MODE_NORMAL: 0, MODE_JUM3A: 0, MODE_IKHTIYAR: 0}
    for k in chats:
        modes[store.get_mode(k)] = modes.get(store.get_mode(k), 0) + 1
    daily = {kind: sum(1 for k in chats if store.get_daily(k, kind)["on"]) for kind in DAILY_KINDS}
    sleeping = sum(1 for k in chats if store.get_sleep_tz(k) is not None)
    paused = sum(1 for k in chats if store.is_paused(k))
    spread = {}
    for k in chats:
        spread[store.get_interval(k)] = spread.get(store.get_interval(k), 0) + 1
    top = sorted(spread.items(), key=lambda x: (-x[1], x[0]))[:5]
    lines = [
        "📊 إحصاءات المحادثات المحفوظة الآن",
        f"• المجموع: {total} (خاص {private}، مجموعات {groups}" + (f"، غير معروف {other}" if other else "") + ")",
        f"• الأوضاع: عادي {modes[MODE_NORMAL]}، جمعة {modes[MODE_JUM3A]}، ذكر محدد {modes[MODE_IKHTIYAR]}",
        f"• أذكار الصباح مفعّلة: {daily['s']}، أذكار المساء مفعّلة: {daily['m']}",
        f"• وقت النوم مفعّل: {sleeping}، إيقاف مؤقت: {paused}",
        "• أكثر المدد استخداماً: " + ("، ".join(f"{interval_phrase(m)} ({n})" for m, n in top) if top else "لا شيء"),
        "",
        "هذه صورة اللحظة من الملف المحفوظ، وليست عدد المستخدمين النشطين شهرياً عند تيليجرام، وعدد أعضاء المجموعات ليس عدد مستخدمي البوت.",
    ]
    return "\n".join(lines)


def _fmt_dt(dt):
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "لا يوجد"


def content_status():
    data = read_content_data()
    if data is None:
        return "غير موجود أو تالف"
    s, m = len(data.get("morning") or []), len(data.get("evening") or [])
    return f"{'معتمد ✅' if data.get('approved') is True else 'غير معتمد بعد'}: صباح {s}، مساء {m}"


def health_text():
    now = datetime.now()
    up = now - health.started
    days, rem = divmod(int(up.total_seconds()), 86400)
    hours, rem = divmod(rem, 3600)
    backups = store.list_backups()
    newest = None
    if backups:
        try:
            newest = datetime.fromtimestamp(os.path.getmtime(backups[0]))
        except OSError:
            newest = None
    errs = "، ".join(f"{k}: {v}" for k, v in sorted(health.errors.items())) or "لا أخطاء منذ التشغيل"
    media = []
    media.append("صورة البداية: " + ("من حسابك" if owner_store.start_photo() else "الملف المحلي"))
    for kind, (_, title, _icon) in DAILY_KINDS.items():
        media.append(f"تسجيل {title.replace('أذكار ', '')}: " + ("مضاف" if owner_store.audio(kind) else "غير مضاف"))
    zone_bad = [k for k in store.chats if not zone_available(store.get_tz_spec(k))]
    lines = [
        "🩺 حالة البوت",
        f"• يعمل منذ: {days} يوم و{hours} ساعة" if days else f"• يعمل منذ: {hours} ساعة و{rem // 60} دقيقة",
        f"• المحادثات المحفوظة: {len(store.chats)}",
        f"• النسخ الاحتياطية: {len(backups)} (آخر ملف: {_fmt_dt(newest)})، تُؤخذ كل ساعة عند تغيّر البيانات",
        f"• آخر نسخة أنشأها هذا التشغيل: {_fmt_dt(store.last_backup_at)}",
        f"• آخر خطأ نسخ: {store.last_error or 'لا يوجد'}",
        f"• الأخطاء: {errs}",
        f"• تنبيهات أُرسلت لك: {health.alerts_sent}",
        f"• محتوى الصباح والمساء: {content_status()}",
        "• " + "، ".join(media),
    ]
    if zone_bad:
        lines.append(f"• تحذير: {len(zone_bad)} محادثة بمنطقة زمنية مسماة وقاعدة المناطق غير متاحة (ثبّت tzdata)")
    lines += ["", "إن توقف الهاتف أو Termux كلياً فلن يستطيع البوت إبلاغك بنفسه."]
    return "\n".join(lines)


# ---------- المحتوى ----------

def read_content_data():
    try:
        with open(CONTENT_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def validate_content(data):
    """يتحقق من بنية ملف المحتوى فقط (لا من صحة النص الديني). يعيد (ok, رسالة)."""
    if not isinstance(data, dict):
        return False, "الملف ليس كائن JSON."
    for key in ("morning", "evening"):
        items = data.get(key)
        if not isinstance(items, list) or not items:
            return False, f"القسم {key} مفقود أو فارغ."
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip():
                return False, f"{key}: البند {i} بلا نص."
            if "count" in item and item["count"] is not None and (not isinstance(item["count"], int) or isinstance(item["count"], bool) or item["count"] < 1):
                return False, f"{key}: عدد غير صحيح في البند {i}."
            if "source" in item and item["source"] is not None and not isinstance(item["source"], str):
                return False, f"{key}: مصدر غير نصي في البند {i}."
            if len(render_item(key, items, i - 1)) > 4000:
                return False, f"{key}: البند {i} أطول من حد رسالة تيليجرام."
    return True, "البنية سليمة."


def render_item(section, items, index):
    title = {"morning": "أذكار الصباح", "evening": "أذكار المساء"}[section]
    item = items[index]
    parts = [f"{title} ({index + 1}/{len(items)})", "", item["text"].strip()]
    if item.get("count"):
        parts += ["", f"التكرار: {item['count']}"]
    if item.get("source"):
        parts += ["", f"المصدر: {item['source']}"]
    return "\n".join(parts)


def adopt_content(data):
    """يكتب ملف المحتوى بعد تأكيد المالك: نسخة من القديم أولاً ثم استبدال آمن بقيمة approved=true."""
    new = dict(data)
    new["approved"] = True
    snapshot_file(CONTENT_FILE, "azkar_daily_content")
    _atomic_write(CONTENT_FILE, json.dumps(new, ensure_ascii=False, indent=2))


# ---------- الاستعادة ----------

def backup_path(name):
    if not isinstance(name, str) or not BACKUP_NAME_RE.match(name):
        return None
    path = os.path.join(store.backup_dir, name)
    return path if os.path.isfile(path) else None


def restore_diff(chats):
    now = set(store.chats)
    old = set(chats)
    changed = sum(1 for k in now & old if store.chats[k] != chats[k])
    return {"now": len(now), "backup": len(old), "added": len(old - now), "removed": len(now - old), "changed": changed}


def apply_restore(application, chats):
    """يستبدل المحادثات الحالية بنسخة سليمة ويعيد جدولة كل شيء. يعيد (ok, رسالة)."""
    old_keys = set(store.chats)
    store.last_error = None
    store.backup_now()    # نسخة أمان من الحالة الحالية (تُتجاهل إن لم تتغير)
    if store.last_error:
        return False, f"تعذّر أخذ نسخة أمان من الحالة الحالية، فلم أستعد شيئاً: {store.last_error}"
    previous = store.chats
    store.chats = chats
    store.last_save_error = None
    store.save(replace=True)
    if store.last_save_error:
        store.chats = previous
        return False, "تعذّر حفظ الملف، فأبقيت الحالة الحالية كما هي."
    def reschedule(target):
        for k in old_keys | set(chats) | set(target):
            cancel_scheduled(application, k)
            cancel_daily(application, k)
        for k in target:
            try:
                schedule_for_chat(application, int(k), replace=True)
                schedule_daily(application, int(k))
            except (ValueError, TypeError):
                logger.warning("معرّف محادثة غير صالح في النسخة: %s", k)
    try:
        reschedule(chats)
    except Exception as e:   # فشل الجدولة: نرجع الحالة السابقة كاملة (ملف + جداول)
        logger.exception("فشلت إعادة الجدولة بعد الاستعادة")
        store.chats = previous
        store.save(replace=True)
        try:
            reschedule(previous)
        except Exception:
            logger.exception("تعذّرت إعادة جداول الحالة السابقة")
        return False, "تعذّرت إعادة جدولة التذكيرات، فأعدت الحالة السابقة كما كانت."
    return True, f"تمت الاستعادة: {len(chats)} محادثة، وأُعيدت جدولة التذكيرات."


# ---------- لوحات المالك ----------

def owner_panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 الإحصاءات", callback_data="ow:st"), InlineKeyboardButton("🩺 حالة البوت", callback_data="ow:hl")],
        [InlineKeyboardButton("💾 نسخة احتياطية الآن", callback_data="ow:bk"), InlineKeyboardButton("♻️ استعادة نسخة", callback_data="ow:rs")],
        [InlineKeyboardButton("🖼️ الصورة والتسجيلات", callback_data="ow:md"), InlineKeyboardButton("📝 الرسالة والمحتوى", callback_data="ow:ct")],
        [InlineKeyboardButton("📩 رسائل المستخدمين", callback_data="ow:ms:0"), InlineKeyboardButton("📢 رسالة للجميع", callback_data="ow:bc")],
        [InlineKeyboardButton("📣 مراسلة المشرفين", callback_data="ow:sup")],
    ])


def content_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("معاينة رسالة البداية", callback_data="ow:sp")],
        [InlineKeyboardButton("تعديل رسالة البداية", callback_data="ow:se")],
        [InlineKeyboardButton("معاينة المحتوى الحالي", callback_data="ow:cc")],
        [InlineKeyboardButton("رجوع", callback_data="ow:home")],
    ])


def confirm_keyboard(ok_data, ok_label="✅ اعتماد", cancel_label="إلغاء"):
    return InlineKeyboardMarkup([[InlineKeyboardButton(ok_label, callback_data=ok_data), InlineKeyboardButton(cancel_label, callback_data="ow:x")]])


def viewer_markup(section, index, total):
    row = []
    if index > 0:
        row.append(InlineKeyboardButton("➡️ السابق", callback_data=f"ow:cv:{section}:{index - 1}"))
    if index + 1 < total:
        row.append(InlineKeyboardButton("التالي ⬅️", callback_data=f"ow:cv:{section}:{index + 1}"))
    rows = [row] if row else []
    other = "m" if section == "s" else "s"
    rows.append([InlineKeyboardButton("عرض " + ("المساء" if other == "m" else "الصباح"), callback_data=f"ow:cv:{other}:0")])
    return InlineKeyboardMarkup(rows)


SECTION = {"s": "morning", "m": "evening"}


def _pending(context):
    store_ = context.application.bot_data.setdefault("owner_pending", {})
    for k in [k for k, v in store_.items() if isinstance(v, dict) and time.monotonic() - v.get("t", 0) > PENDING_SECONDS]:
        store_.pop(k, None)
    return store_


def _set_pending(context, key, **value):
    _pending(context)[key] = dict(value, t=time.monotonic())


async def cmd_owner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/owner: لوحة المالك (لا ردّ لغير المالك)."""
    if not is_owner(update):
        return
    await context.bot.send_message(
        update.effective_chat.id,
        "لوحة المالك. تستطيع هنا أيضاً إرسال صورة (كصورة لا كملف) أو تسجيل صوتي، أو ملف JSON للمحتوى، فأعرضه لك قبل الاعتماد.",
        reply_markup=owner_panel_keyboard(),
    )


async def send_media_by_id(bot, chat_id, entry, caption=None, reply_markup=None):
    if entry["type"] == "voice":
        return await bot.send_voice(chat_id=chat_id, voice=entry["file_id"], caption=caption, reply_markup=reply_markup)
    return await bot.send_audio(chat_id=chat_id, audio=entry["file_id"], caption=caption, reply_markup=reply_markup)


async def on_owner_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """صورة أو صوت يرسله المالك في الخاص: معاينة ثم اعتماد. غير المالك يعامَل كرسالة خاصة عادية."""
    if not is_owner(update):
        await on_private_message(update, context)
        return
    if await owner_reply_to_user(update, context):
        return
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    if "await_sup_media" in _pending(context):
        await take_supervisor_media(update, context)
        return
    if "await_broadcast" in _pending(context):
        await take_broadcast_message(update, context)
        return
    if message.photo:
        best = message.photo[-1]
        _set_pending(context, "media", kind="photo", file_id=best.file_id, unique_id=best.file_unique_id)
        try:
            text = current_start_text()
            await bot.send_photo(chat.id, best.file_id, caption=text if len(text) <= 1024 else None)
        except TelegramError:
            await bot.send_message(chat.id, "تعذّر عرض هذه الصورة. أعد إرسالها كصورة عادية.")
            return
        await bot.send_message(chat.id, "هذه معاينة رسالة البداية بهذه الصورة. أتعتمدها صورةً للبداية لجميع المحادثات الجديدة؟ أو صورةً لتذكير الصيام؟",
                               reply_markup=InlineKeyboardMarkup([
                                   [InlineKeyboardButton("✅ اعتماد صورة البداية", callback_data="ow:mp:ph")],
                                   [InlineKeyboardButton("🌙 صورة خاصة بالاثنين", callback_data="ow:mp:fm"),
                                    InlineKeyboardButton("🌙 صورة خاصة بالخميس", callback_data="ow:mp:fh")],
                                   [InlineKeyboardButton("🌙 صورة الاثنين والخميس معاً (احتياط)", callback_data="ow:mp:ff")],
                                   [InlineKeyboardButton("🌕 صورة تذكير الأيام البيض", callback_data="ow:mp:fw")],
                                   [InlineKeyboardButton("🌅 صورة أذكار الصباح", callback_data="ow:mp:ds"),
                                    InlineKeyboardButton("🌙 صورة أذكار المساء", callback_data="ow:mp:dm")],
                                   [InlineKeyboardButton("إلغاء", callback_data="ow:x")],
                               ]))
        return
    media = message.voice or message.audio
    ftype = "voice" if message.voice else "audio"
    if media is None:
        return   # فيديو/ملصق/غيره من المالك خارج وضع الإرسال للجميع: لا شيء يُفعل
    _set_pending(context, "media", kind=ftype, file_id=media.file_id, unique_id=media.file_unique_id, duration=getattr(media, "duration", None))
    entry = {"file_id": media.file_id, "type": ftype}
    try:
        await send_media_by_id(bot, chat.id, entry)
    except TelegramError:
        await bot.send_message(chat.id, "تعذّر عرض هذا التسجيل.")
        return
    await bot.send_message(chat.id, "هذا التسجيل: لأي قسم تعتمده؟ يُرسل تلقائياً مع تذكير الأذكار لمن لم يُلغِه، ويبقى زر الاستماع متاحاً.", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("🌅 تسجيل الصباح", callback_data="ow:mp:as"), InlineKeyboardButton("🌙 تسجيل المساء", callback_data="ow:mp:am")],
        [InlineKeyboardButton("إلغاء", callback_data="ow:x")],
    ]))


async def on_owner_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ملف يرسله المالك: JSON للمحتوى يُفحص ويُعرض قبل الاعتماد."""
    if not is_owner(update):
        await on_private_message(update, context)
        return
    if await owner_reply_to_user(update, context):
        return
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    if "await_sup_media" in _pending(context):
        await take_supervisor_media(update, context)
        return
    if "await_broadcast" in _pending(context):
        await take_broadcast_message(update, context)
        return
    doc = message.document
    name = (doc.file_name or "").lower()
    if not name.endswith(".json"):
        await bot.send_message(chat.id, "الملفات المقبولة هنا: JSON للمحتوى. الصورة تُرسل كصورة عادية لا كملف.")
        return
    if (doc.file_size or 0) > 2_000_000:
        await bot.send_message(chat.id, "الملف أكبر من 2 ميغابايت.")
        return
    try:
        tg_file = await bot.get_file(doc.file_id)
        raw = bytes(await tg_file.download_as_bytearray())
        data = json.loads(raw.decode("utf-8"))
    except (TelegramError, ValueError, UnicodeDecodeError):
        await bot.send_message(chat.id, "تعذّرت قراءة الملف كـ JSON سليم.")
        return
    ok, why = validate_content(data)
    if not ok:
        await bot.send_message(chat.id, f"لم يُقبل الملف: {why} لم يتغير شيء.")
        return
    _set_pending(context, "content", data=data)
    await send_content_preview(bot, chat.id, data, "الملف الذي أرسلته")
    await bot.send_message(chat.id, "عاينت الشكل الذي سيصل للمستخدمين. أتعتمد هذا المحتوى لجميع المحادثات؟ لا تُرسل رسائل جماعية، يُستخدم في الأذكار القادمة.",
                           reply_markup=confirm_keyboard("ow:ca:up", "✅ اعتماد للجميع"))


async def send_content_preview(bot, chat_id, data, label):
    s, m = data["morning"], data["evening"]
    await bot.send_message(chat_id, f"معاينة {label}: صباح {len(s)} بنداً، مساء {len(m)} بنداً. هذا أول بند من كل قسم كما يصل للمستخدمين:")
    await bot.send_message(chat_id, render_item("morning", s, 0))
    await bot.send_message(chat_id, render_item("evening", m, 0))
    await bot.send_message(chat_id, "لتصفح كل البنود:", reply_markup=viewer_markup("s", 0, len(s)))


BROADCAST_MEDIA_ATTRS = ("photo", "video", "animation", "document", "voice", "audio", "video_note", "sticker")


async def take_broadcast_message(update, context):
    """الرسالة التالية للمالك بعد «رسالة للجميع»: نص، أو مرفق (صورة/فيديو/ملف/صوت) مع نص أو بدونه. تُعرض ثم تُعتمد بزر."""
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    pend = _pending(context)
    if getattr(message, "media_group_id", None):
        seen = context.application.bot_data.get("bc_album_warned")
        if seen != message.media_group_id:
            context.application.bot_data["bc_album_warned"] = message.media_group_id
            await bot.send_message(chat.id, "الألبومات (عدة ملفات معاً) غير مدعومة هنا. أرسل ملفاً واحداً في كل رسالة. ما زلت أنتظر رسالتك.")
        return True
    has_media = any(getattr(message, a, None) for a in BROADCAST_MEDIA_ATTRS)
    text = message.text or message.caption or ""
    if not has_media and not text.strip():
        await bot.send_message(chat.id, "هذا النوع من الرسائل غير مدعوم هنا. أرسل نصاً أو صورة أو فيديو أو ملفاً أو تسجيلاً صوتياً. ما زلت أنتظر رسالتك.")
        return True
    if not has_media and len(text) > 4096:
        await bot.send_message(chat.id, "النص أطول من 4096 حرفاً. لم يُرسل شيء، ابدأ من جديد.")
        pend.pop("await_broadcast", None)
        return True
    pend.pop("await_broadcast", None)
    try:
        await bot.copy_message(chat.id, chat.id, message.message_id)
    except TelegramError as exc:
        await bot.send_message(chat.id, f"تعذّر عرض الرسالة: {sanitize(exc)[:200]}. لم يُرسل شيء.")
        return True
    _set_pending(context, "broadcast", chat=chat.id, mid=message.message_id)
    n = len([k for k in store.chats if k != str(OWNER_ID)])
    await bot.send_message(chat.id, f"هذه الرسالة كما ستصل. ستُرسل إلى {n} محادثة (الخاص والمجموعات). أترسلها؟",
                           reply_markup=confirm_keyboard("ow:bc2:ok", "✅ إرسال للجميع"))
    return True


async def handle_owner_text(update, context):
    """نص من المالك بينما ننتظر منه رسالة البداية الجديدة. يعيد True إن عالجه."""
    pend = _pending(context)
    if "await_broadcast" in pend:
        return await take_broadcast_message(update, context)
    if "await_sup_id" in pend:
        return await take_supervisor_id(update, context)
    if "await_sup_text" in pend:
        return await take_supervisor_message(update, context)
    if "await_start_text" not in pend:
        return False
    message, bot, chat = update.effective_message, context.bot, update.effective_chat
    text = message.text or ""
    pend.pop("await_start_text", None)
    if not text.strip() or len(text) > 4096:
        await bot.send_message(chat.id, "النص فارغ أو أطول من 4096 حرفاً. لم يتغير شيء.")
        return True
    _set_pending(context, "start_text", text=text)
    await send_welcome(bot, chat.id, text=text, preview=True)
    await bot.send_message(chat.id, "هذه رسالة البداية كما ستصل. أتعتمدها لجميع من يبدأ البوت بعد الآن؟",
                           reply_markup=confirm_keyboard("ow:st2:ok", "✅ اعتماد"))
    return True


async def owner_button(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    query, bot, chat = update.callback_query, context.bot, update.effective_chat
    parts = data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    arg = parts[2:] if len(parts) > 2 else []
    pend = _pending(context)

    async def say(text, markup=None):
        await bot.send_message(chat.id, text, reply_markup=markup)

    if act == "home":
        await say("لوحة المالك:", owner_panel_keyboard())
    elif act == "x":
        pend.pop("media", None); pend.pop("content", None); pend.pop("start_text", None); pend.pop("await_start_text", None); pend.pop("await_broadcast", None); pend.pop("broadcast", None)
        pend.pop("await_sup_text", None); pend.pop("sup_msg", None); pend.pop("await_sup_id", None); pend.pop("await_sup_media", None)
        await say("أُلغي. لم يتغير شيء.")
    elif act == "bc":
        _set_pending(context, "await_broadcast")
        await say("أرسل الآن الرسالة التي تريد إرسالها لجميع المحادثات: نصاً (حتى 4096 حرفاً)، أو صورة أو فيديو أو ملفاً أو تسجيلاً صوتياً مع نص أو بدونه، ملفاً واحداً في كل مرة. سأعرضها لك قبل الإرسال.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    elif act == "bc2":
        item = pend.pop("broadcast", None)
        if not item:
            await say("لا رسالة معلّقة. ابدأ من «رسالة للجميع».")
            return
        context.application.create_task(run_broadcast(context.bot, item if "mid" in item else item.get("text", "")))
        await say("بدأ الإرسال. سأخبرك بالنتيجة عند الانتهاء.")
    elif act == "sup":
        try:
            await refresh_group_admins(bot, force=True)   # يقرأ مشرفي المجموعات عند الفتح
        except Exception:   # noqa: BLE001 - التحديث لا يجوز أن يُفشل اللوحة
            logger.exception("تعذر تحديث مشرفي المجموعات")
        items = supervisors_list()
        await say(f"📣 مراسلة المشرفين: {len(items)} شخصاً (مشرفو القنوات والمجموعات ومن أضاف البوت).\n"
                  "اختر: إرسال إلى واحد بعينه، أو إلى الجميع.",
                  supervisors_menu_markup(len(items)))
    elif act == "su1":
        try:
            page = int(arg[0]) if arg else 0
        except ValueError:
            page = 0
        try:
            await refresh_group_admins(bot)
        except Exception:   # noqa: BLE001
            logger.exception("تعذر تحديث مشرفي المجموعات")
        text, markup = supervisors_page_text(page)
        await say(text, markup)
    elif act == "su6":
        item = pend.get("sup_msg")
        if not item:
            await say("لا رسالة معلّقة. ابدأ من «📣 مراسلة المشرفين».")
            return
        _set_pending(context, "await_sup_media")
        await say("أرسل الآن الصورة أو الملف أو التسجيل الصوتي الذي تريد إرفاقه. النص يبقى كما كتبته، وسأعيد المعاينة مع المرفق.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    elif act == "su5":
        try:
            await refresh_group_admins(bot, force=True)
        except Exception:   # noqa: BLE001
            logger.exception("تعذر تحديث مشرفي المجموعات")
        text, markup = supervisors_page_text(0)
        await say(text, markup)
    elif act == "su2":
        try:
            uid = int(arg[0]) if arg else 0
        except ValueError:
            uid = 0
        item = next((x for x in supervisors_list() if x["id"] == uid), None)
        if not item:
            await say("لم أجد هذا المشرف في القائمة.")
            return
        _set_pending(context, "await_sup_text", target=uid)
        await say(f"اكتب الرسالة التي تريد إرسالها إلى {supervisor_label(item)} (نص حتى 4096 حرفاً). سأعرضها قبل الإرسال.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    elif act == "su4":
        _set_pending(context, "await_sup_id")
        await say("أرسل المعرّف الرقمي الذي تريد مراسلته (مستخدم أو محادثة). سأتحقق منه قبل أي إرسال.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    elif act == "sua":
        n = len(supervisors_list())
        _set_pending(context, "await_sup_text", target="all")
        await say(f"اكتب الرسالة التي تريد إرسالها إلى جميع المشرفين ({n}). سأعرضها قبل الإرسال.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
    elif act == "su3":
        item = pend.pop("sup_msg", None)
        if not item:
            await say("لا رسالة معلّقة. ابدأ من «📣 مراسلة المشرفين».")
            return
        context.application.create_task(run_supervisor_send(context.bot, item.get("text", ""), item.get("target"), item.get("media")))
        await say("بدأ الإرسال. سأخبرك بالنتيجة عند الانتهاء.")
    elif act == "ms":
        try:
            want = int(arg[0]) if arg else 0
        except ValueError:
            want = 0
        text, pg, pages = inbox_page_text(want)
        row = []
        if pg > 0:
            row.append(InlineKeyboardButton("➡️ الأحدث", callback_data=f"ow:ms:{pg - 1}"))
        if pg + 1 < pages:
            row.append(InlineKeyboardButton("الأقدم ⬅️", callback_data=f"ow:ms:{pg + 1}"))
        await say(text, InlineKeyboardMarkup([row] if row else []) if row else None)
    elif act == "st":
        await say(stats_text())
    elif act == "hl":
        await say(health_text())
    elif act == "bk":
        store.last_error = None
        path = store.backup_now()
        if store.last_error:
            await say(f"❌ فشل إنشاء النسخة: {sanitize(store.last_error)}")
        elif path:
            await say(f"✅ أُنشئت نسخة: {os.path.basename(path)}")
        elif not store.chats:
            await say("لا محادثات محفوظة، فلا نسخة تُنشأ.")
        else:
            await say("لا تغيير منذ آخر نسخة، فلا حاجة لنسخة جديدة.")
    elif act == "rs":
        rows = []
        lines = ["♻️ أحدث النسخ السليمة (اختر واحدة لأرى أثرها قبل أي تغيير):"]
        for path in store.list_backups()[:5]:
            try:
                chats = ChatStore._read_chats(path)
            except (OSError, ValueError, AttributeError):
                continue
            name = os.path.basename(path)
            lines.append(f"• {name}: {len(chats)} محادثة")
            rows.append([InlineKeyboardButton(f"{name[11:24]} ({len(chats)})", callback_data=f"ow:rp:{name}")])
        if not rows:
            await say("لا توجد نسخة سليمة.")
        else:
            rows.append([InlineKeyboardButton("إلغاء", callback_data="ow:x")])
            await say("\n".join(lines), InlineKeyboardMarkup(rows))
    elif act in ("rp", "rc", "rg"):
        path = backup_path(arg[0] if arg else "")
        if not path:
            await say("هذه النسخة غير موجودة.")
            return
        try:
            chats = ChatStore._read_chats(path)
        except (OSError, ValueError, AttributeError):
            await say("هذه النسخة غير سليمة، لن أستعيدها.")
            return
        name = os.path.basename(path)
        d = restore_diff(chats)
        if act == "rp":
            await say(f"أثر استعادة {name}:\n• الآن: {d['now']} محادثة، في النسخة: {d['backup']}\n• ستعود محادثات غير موجودة الآن: {d['added']}\n• ستختفي محادثات موجودة الآن: {d['removed']}\n• ستتغير إعدادات: {d['changed']}\nالاستعادة تعيد الإعدادات إلى وقت النسخة.",
                      InlineKeyboardMarkup([[InlineKeyboardButton("متابعة", callback_data=f"ow:rc:{name}"), InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
        elif act == "rc":
            await say("تأكيد أخير: ستُستبدل الإعدادات الحالية بهذه النسخة بعد أخذ نسخة أمان من الحالة الحالية. أتستعيد الآن؟",
                      InlineKeyboardMarkup([[InlineKeyboardButton("نعم، استعد الآن", callback_data=f"ow:rg:{name}"), InlineKeyboardButton("إلغاء", callback_data="ow:x")]]))
        else:
            ok, msg_text = apply_restore(context.application, chats)
            await say(("✅ " if ok else "❌ ") + msg_text)
    elif act == "md":
        lines = ["🖼️ الصورة والتسجيلات",
                 "• صورة البداية: " + ("من حسابك" if owner_store.start_photo() else "الملف المحلي azkar_start_image.png")]
        for kind, (_, title, _icon) in DAILY_KINDS.items():
            lines.append(f"• تسجيل {title}: " + ("مضاف" if owner_store.audio(kind) else "غير مضاف"))
        for kind, (title, _icon) in FAST_KINDS.items():
            lines.append(f"• صورة تذكير {title}: " + ("مضافة" if owner_store.fast_photo(kind) else "غير مضافة (يصل النص وحده)"))
        lines.append("• صورة الاثنين: " + ("مضافة" if owner_store.fast_photo("f:mon") else "غير مضافة (تُستعمل صورة الاثنين والخميس)"))
        lines.append("• صورة الخميس: " + ("مضافة" if owner_store.fast_photo("f:thu") else "غير مضافة (تُستعمل صورة الاثنين والخميس)"))
        for kind, (_, title, _icon) in DAILY_KINDS.items():
            lines.append(f"• صورة {title}: " + ("مضافة" if owner_store.fast_photo("d:" + kind) else "غير مضافة"))
        lines.append("\nلتغيير أي منها أرسل هنا صورة (كصورة لا كملف) أو تسجيلاً صوتياً، فأعرضه لك وتعتمده بزر. التسجيل يُرسل لمن يطلبه فقط.")
        await say("\n".join(lines))
    elif act == "mp":
        m = pend.get("media")
        which = arg[0] if arg else ""
        if not m:
            await say("انتهت صلاحية المعاينة أو لا يوجد ملف معلق. أعد إرساله.")
            return
        if which == "ph" and m["kind"] == "photo":
            ok = owner_store.set_start_photo(m["file_id"], m.get("unique_id", ""))
            label = "صورة البداية"
        elif which in ("ff", "fw") and m["kind"] == "photo":
            kind = "f" if which == "ff" else "w"
            ok = owner_store.set_fast_photo(kind, m["file_id"], m.get("unique_id", ""))
            label = "صورة تذكير صيام " + FAST_KINDS[kind][0]
        elif which in ("fm", "fh") and m["kind"] == "photo":
            ok = owner_store.set_fast_photo("f:mon" if which == "fm" else "f:thu", m["file_id"], m.get("unique_id", ""))
            label = "صورة تذكير " + ("الاثنين" if which == "fm" else "الخميس")
        elif which in ("ds", "dm") and m["kind"] == "photo":
            kind = "s" if which == "ds" else "m"
            ok = owner_store.set_fast_photo("d:" + kind, m["file_id"], m.get("unique_id", ""))
            label = "صورة " + DAILY_KINDS[kind][1]
        elif which in ("as", "am") and m["kind"] in ("voice", "audio"):
            kind = "s" if which == "as" else "m"
            ok = owner_store.set_audio(kind, m["file_id"], m["kind"], m.get("unique_id", ""), m.get("duration"))
            label = "تسجيل " + DAILY_KINDS[kind][1].replace("أذكار ", "")
        else:
            await say("هذا الاختيار لا يناسب نوع الملف المرسل.")
            return
        pend.pop("media", None)
        await say(f"✅ حُفظ {label}." if ok else "❌ تعذّر حفظ الإعداد، لم يتغير شيء.")
    elif act == "ct":
        await say("📝 الرسالة والمحتوى", content_menu_keyboard())
    elif act == "sp":
        await send_welcome(bot, chat.id, preview=True)
    elif act == "se":
        _set_pending(context, "await_start_text")
        await say("أرسل الآن نص رسالة البداية الجديد كاملاً في رسالة واحدة (حتى 4096 حرفاً). ستراه كما سيصل قبل أي اعتماد.",
                  InlineKeyboardMarkup([[InlineKeyboardButton("إلغاء", callback_data="ow:x"), InlineKeyboardButton("الرجوع للنص الأصلي", callback_data="ow:st2:reset")]]))
    elif act == "st2":
        which = arg[0] if arg else ""
        if which == "ok":
            p = pend.get("start_text")
            if not p:
                await say("انتهت صلاحية المعاينة. ابدأ من جديد.")
                return
            ok = owner_store.set_start_text(p["text"])
            pend.pop("start_text", None)
            await say("✅ اعتُمدت رسالة البداية الجديدة." if ok else "❌ تعذّر الحفظ، لم يتغير شيء.")
        elif which == "reset":
            pend.pop("await_start_text", None)
            ok = owner_store.set_start_text(None)
            await say("✅ عادت رسالة البداية إلى النص الأصلي." if ok else "❌ تعذّر الحفظ.")
    elif act == "cc":
        data_ = read_content_data()
        ok, why = validate_content(data_) if data_ is not None else (False, "الملف غير موجود أو تالف.")
        if not ok:
            await say(f"المحتوى الحالي غير صالح للعرض: {why}")
            return
        await send_content_preview(bot, chat.id, data_, "المحتوى الحالي")
        if data_.get("approved") is True:
            await say("المحتوى الحالي معتمد ويعمل.")
        else:
            _set_pending(context, "content", data=data_)
            await say("المحتوى الحالي غير معتمد، فلا يستطيع أحد تفعيل الأذكار الآن. أتعتمده كما عاينته؟",
                      confirm_keyboard("ow:ca:up", "✅ اعتماد للجميع"))
    elif act == "cv":
        sec, idx = (arg + ["s", "0"])[:2] if len(arg) >= 2 else ("s", "0")
        data_ = (pend.get("content") or {}).get("data") or read_content_data()
        if sec not in SECTION or not isinstance(data_, dict) or not validate_content(data_)[0]:
            return
        items = data_[SECTION[sec]]
        try:
            i = int(idx)
        except ValueError:
            return
        if not (0 <= i < len(items)):
            return
        try:
            await query.edit_message_text(render_item(SECTION[sec], items, i), reply_markup=viewer_markup(sec, i, len(items)))
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                logger.warning("تعذّر تحديث العارض: %s", exc)
    elif act == "ca":
        p = pend.get("content")
        if not p:
            await say("انتهت صلاحية المعاينة. ابدأ من جديد.")
            return
        ok, why = validate_content(p["data"])
        if not ok:
            await say(f"لم يُعتمد: {why}")
            return
        try:
            adopt_content(p["data"])
        except OSError as exc:
            await say(f"❌ تعذّر الحفظ، لم يتغير شيء: {sanitize(exc)}")
            return
        pend.pop("content", None)
        await say("✅ اعتُمد المحتوى. صار متاحاً للتفعيل ويُستخدم في الأذكار القادمة، ولم تُرسل رسائل جماعية. النسخة السابقة محفوظة في owner_backups.")


async def on_error(update, context):
    """أي خطأ غير معالَج: تسجيله وعدّه وتنبيه المالك (مرة كل ساعة لكل نوع) بلا أي توكن."""
    err = context.error
    name = type(err).__name__
    logger.error("خطأ غير معالَج: %s", sanitize(err))
    health.errors[name] = health.errors.get(name, 0) + 1
    await notify_owner(context.bot, f"⚠️ خطأ في البوت: {name}: {str(err)[:300]}", key=f"err:{name}", gap=3600)


# ============================== المعالجات ==============================

@admin_only
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """الاستجابة لـ /start: الصورة + رسالة الشرح + قائمة الأزرار + تسجيل المحادثة وبدء التذكير."""
    chat = update.effective_chat
    user = update.effective_user
    title = chat.title or (user.full_name if user else "")
    store.register(chat.id, title or "", chat.type)
    schedule_for_chat(context.application, chat.id)
    await send_welcome(context.bot, chat.id)


@admin_only
async def cmd_jum3a(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تفعيل نمط الجمعة لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_JUM3A)
    schedule_for_chat(context.application, chat.id, replace=True)
    await update.effective_message.reply_text(mode_confirm_text(chat.id, MODE_JUM3A), reply_markup=mode_confirm_markup(MODE_JUM3A))


@admin_only
async def cmd_normal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """العودة إلى النمط العادي لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_NORMAL)
    schedule_for_chat(context.application, chat.id, replace=True)
    await update.effective_message.reply_text(mode_confirm_text(chat.id, MODE_NORMAL), reply_markup=mode_confirm_markup(MODE_NORMAL))


@admin_only
async def cmd_ikhtiyar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ikhtiyar: قائمة الأذكار المتاحة بالأزرار — بعد الاختيار تظهر مدد التكرار."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    await update.effective_message.reply_text(IKHTIYAR_PROMPT, reply_markup=adhkar_keyboard())


@admin_only
async def cmd_sabah(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/sabah: قائمة التفعيل إن لم تكن مفعّلة، وإلا تظهر الأذكار مباشرة."""
    await command_daily(update.effective_chat, context, "s")


@admin_only
async def cmd_masaa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/masaa: قائمة التفعيل إن لم تكن مفعّلة، وإلا تظهر الأذكار مباشرة."""
    await command_daily(update.effective_chat, context, "m")


@admin_only
async def cmd_siyam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/siyam: قائمة تذكير الصيام (الاثنين والخميس، الأيام البيض، الصور)."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    await context.bot.send_message(chat.id, "🌙🌕 تذكير الصيام: يصل مساء اليوم السابق للصيام. اختر ما تريد:", reply_markup=fast_menu_keyboard(chat.id))


NO_CONTENT_TEXT = "نصوص أذكار الصباح والمساء لم تُضَف بعد، فلا يمكن تفعيلها الآن."


def reading_markup(kind, index, total):
    row = []
    if index > 0:
        row.append(InlineKeyboardButton("➡️ السابق", callback_data=f"dz:{kind}:go:{index - 1}"))
    if index + 1 < total:
        row.append(InlineKeyboardButton("التالي ⬅️", callback_data=f"dz:{kind}:go:{index + 1}"))
    rows = [row] if row else []
    if index == 0:
        rows += audio_row(kind)
    return InlineKeyboardMarkup(rows) if rows else None


def sleep_window_text(chat_id):
    start, end = store.get_sleep_window(chat_id)
    if start == (SLEEP_START_HOUR, 0) and end == (SLEEP_END_HOUR, 0):
        return "من 11 ليلاً إلى 6 صباحاً"
    return f"من {format_time(*start)} إلى {format_time(*end)}"


async def ask_typed(chat, context, user, what, prompt, **extra):
    """يطلب كتابة قيمة: في الخاص الرسالة التالية، وفي المجموعة رد مشرف على رسالة البوت (10 دقائق)."""
    text = prompt + ("\nفي المجموعة: اكتبه ردًا على هذه الرسالة." if chat.type != "private" else "")
    sent = await context.bot.send_message(chat.id, text)
    pending = context.application.bot_data.setdefault("await_time", {})
    pending[(chat.id, user.id)] = {"what": what, "expires": time.monotonic() + AWAIT_TIME_SECONDS,
                                   "prompt_id": sent.message_id, **extra}


TZDATA_MISSING_TEXT = (
    "⚠️ لا أستطيع تتبع التوقيت الصيفي لـ{name} لأن قاعدة المناطق الزمنية غير مثبّتة على هذا الجهاز. "
    "لم أغيّر أي إعداد عندك.\n\n"
    "اختر «GMT يدوي ✍️» لكتابة الفرق بنفسك، أو ثبّت الحزمة بالأمر: pip install tzdata ثم أعد تشغيل البوت."
)


async def apply_tz(chat, context, spec, manual_cb=None):
    """يحفظ توقيت المحادثة (للنوم والصباح والمساء) ويعيد جدولة أذكار الصباح والمساء.
    يعيد النص، أو None إذا تعذّرت المنطقة (لا يُحفظ شيء ولا رجوع صامت للفرق القياسي)."""
    if not zone_available(spec):
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("GMT يدوي ✍️", callback_data=manual_cb)]]) if manual_cb else None
        await context.bot.send_message(chat.id, TZDATA_MISSING_TEXT.format(name=spec.get("label", "")), reply_markup=markup)
        return None
    store.register(chat.id, chat.title or "", chat.type)
    store.set_tz(chat.id, spec)
    schedule_daily(context.application, chat.id)
    schedule_fast(context.application, chat.id)
    return spec_label(spec)


async def enable_sleep(chat, context, spec):
    label = await apply_tz(chat, context, spec, manual_cb="sl:man")
    if label is None:
        return
    off = spec_offset_minutes(spec) or 0
    store.set_sleep(chat.id, True, off / 60, label)
    await context.bot.send_message(chat.id, SLEEP_ON_TEXT.format(label=label, window=sleep_window_text(chat.id)))


async def apply_interval(chat, context, minutes, ik=None):
    store.register(chat.id, chat.title or "", chat.type)
    if ik is not None:
        store.set_ikhtiyar(chat.id, ik, minutes)
        schedule_for_chat(context.application, chat.id, replace=True)
        await context.bot.send_message(chat.id, IKHTIYAR_DONE.format(dhikr=ADHKAR[ik], every=interval_phrase(minutes)))
        return
    store.set_interval(chat.id, minutes)
    schedule_for_chat(context.application, chat.id, replace=True)
    await context.bot.send_message(chat.id, f"✅ تم ضبط مدة التذكير: {interval_phrase(minutes)}.")


async def command_daily(chat, context, kind):
    """أمر /sabah أو /masaa: غير مفعّل -> قائمة التفعيل؛ مفعّل -> الذكر الأول بزر «التالي» فقط."""
    store.register(chat.id, chat.title or "", chat.type)
    if not load_daily_items(kind):
        await context.bot.send_message(chat.id, NO_CONTENT_TEXT)
        return
    if store.get_daily(chat.id, kind)["on"]:
        await open_daily_now(chat, context, kind)
    else:
        await context.bot.send_message(chat.id, daily_status_text(chat.id, kind), reply_markup=daily_kind_keyboard(chat.id, kind))


async def open_daily_now(chat, context, kind):
    """فتح الأذكار يدوياً من أولها (لا يتطلب تفعيل التذكير)."""
    store.register(chat.id, chat.title or "", chat.type)
    items = load_daily_items(kind)
    if not items:
        await context.bot.send_message(chat.id, NO_CONTENT_TEXT)
        return
    await context.bot.send_message(chat.id, render_daily_item(kind, 0), reply_markup=reading_markup(kind, 0, len(items)))
    await send_daily_audio_now(context.bot, chat.id, kind)


def daily_status_text(chat_id, kind):
    _, title, icon = DAILY_KINDS[kind]
    cfg = store.get_daily(chat_id, kind)
    tz = store.get_daily_tz(chat_id)
    lines = [f"{icon} {title}"]
    if cfg["on"] and cfg["asr"] and capital_for_spec(store.get_tz_spec(chat_id, "daily")):
        lines.append("الحالة: مفعّل، يصل بعد أذان العصر بساعة في عاصمة دولتك")
    else:
        lines.append(f"الحالة: مفعّل، يصل الساعة {cfg['time']}" if cfg["on"] and cfg["time"] else "الحالة: غير مفعّل")
    lines.append(f"الدولة: {tz[1]}" if tz else "الدولة: لم تُحدَّد بعد")
    return "\n".join(lines)


async def send_daily_audio_now(bot, chat_id, kind):
    """يرسل تسجيل الصباح/المساء فعلاً (إن وُجد وكان مفعّلاً لهذه المحادثة)."""
    entry = owner_store.audio(kind)
    if not entry or not store.daily_media(chat_id):
        return False
    try:
        await send_media_by_id(bot, chat_id, entry)
        return True
    except TelegramError as exc:
        logger.warning("تعذّر إرسال التسجيل إلى %s: %s", chat_id, sanitize(exc))
        notify_owner_later(bot, f"⚠️ تعذّر إرسال تسجيل {DAILY_KINDS[kind][1]} عند التفعيل. قد يلزم رفعه من جديد.", key=f"actaud:{kind}", gap=3600)
        return False


async def finish_daily_enable(chat, context, kind, time_str, asr=False):
    """يحفظ وقت الصباح أو المساء ويفعّله ويجدول، ثم يؤكد. asr=True: المساء بعد العصر بساعة."""
    store.register(chat.id, chat.title or "", chat.type)
    store.set_daily(chat.id, kind, on=True, time_str=None if asr else time_str, asr=asr)
    schedule_daily(context.application, chat.id)
    tz = store.get_daily_tz(chat.id)
    if asr:
        await context.bot.send_message(
            chat.id, f"✅ تم تفعيل {DAILY_KINDS[kind][1]}: يصل بعد أذان العصر بساعة في عاصمة دولتك ({tz[1]}).",
            reply_markup=daily_kind_keyboard(chat.id, kind))
        await send_daily_audio_now(context.bot, chat.id, kind)
        return
    text = f"✅ تم تفعيل {DAILY_KINDS[kind][1]} الساعة {time_str} ({tz[1]})."
    parsed = parse_time(time_str)
    if store.get_sleep_tz(chat.id) is not None and parsed and sleep_window_contains(parsed[0], chat.id, parsed[1]):
        text += "\nملاحظة: هذا الوقت يقع ضمن وقت النوم المفعّل، وأذكار الصباح والمساء تصل في موعدها رغم ذلك."
    await context.bot.send_message(chat.id, text, reply_markup=daily_kind_keyboard(chat.id, kind))
    await send_daily_audio_now(context.bot, chat.id, kind)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """كل أزرار القوائم: توجيه حسب callback_data وتنفيذ الاختيار على المحادثة الحالية."""
    query = update.callback_query
    chat = update.effective_chat
    if query is None or chat is None:
        return
    if chat.type == "channel":   # لا أزرار في القناة: أي زر قديم فيها يُتجاهل بلا أي رد
        await query.answer()
        return
    data = query.data or ""
    bot = context.bot
    if data.startswith("ch:"):   # أزرار إعدادات القنوات: من الخاص، لصاحب القناة أو مشرف فيها
        await channel_button(update, context, data)
        return
    if data.startswith("perm:"):  # أزرار تنبيه الصلاحيات: من الخاص، وللمرسَل إليه وحده
        await perm_button(update, context, data)
        return
    if data.startswith("chm:"):   # زر إيقاف رسالة تعريف القناة
        await channel_intro_mute(update, context, data)
        return
    if data.startswith("ow:"):   # أزرار المالك: خاص + معرّفه فقط، وغيره يُتجاهل بصمت
        if is_owner(update):
            await query.answer()
            await owner_button(update, context, data)
        else:
            await query.answer()
        return
    strict = data in ("menu:msg", "msg:cancel") or data.startswith("grp:")   # مراسلة المالك وتبديل الإعدادات للجميع: للمشرف وحده دائماً
    allowed = await (is_chat_admin(update, context) if strict else can_edit_settings(update, context))
    if not allowed:   # في المجموعات: الأزرار للمشرفين فقط، إلا إن فُتحت الإعدادات للجميع
        await query.answer(NOT_ADMIN_TEXT, show_alert=True)
        return
    await query.answer()

    if data in ("grp:open", "grp:close"):
        store.register(chat.id, chat.title or "", chat.type)
        store.set_open_settings(chat.id, data == "grp:open")
        await bot.send_message(chat.id, "✅ صار بإمكان جميع أعضاء المجموعة تعديل إعدادات البوت. المشرفون وحدهم يستطيعون إيقاف ذلك." if data == "grp:open"
                               else "✅ عادت الإعدادات للمشرفين وحدهم.", reply_markup=main_menu_keyboard(chat.id))
        return

    if data in ("menu:jum3a", "menu:normal"):
        mode = MODE_JUM3A if data == "menu:jum3a" else MODE_NORMAL
        store.register(chat.id, chat.title or "", chat.type)
        store.set_mode(chat.id, mode)
        schedule_for_chat(context.application, chat.id, replace=True)
        await bot.send_message(chat.id, mode_confirm_text(chat.id, mode), reply_markup=mode_confirm_markup(mode))

    elif data == "menu:ik":
        store.register(chat.id, chat.title or "", chat.type)
        await bot.send_message(chat.id, IKHTIYAR_PROMPT, reply_markup=adhkar_keyboard())

    elif data == "menu:sleep":
        tz = store.get_sleep_tz(chat.id)
        text = SLEEP_MENU_PROMPT if tz is None else (
            f"😴 وقت النوم مفعّل حالياً: {store.get_sleep_label(chat.id)}، {sleep_window_text(chat.id)}\n\n{SLEEP_MENU_PROMPT}"
        )
        await bot.send_message(chat.id, text, reply_markup=sleep_menu_keyboard())

    elif data == "sl:pick":
        await bot.send_message(chat.id, SLEEP_TZ_PROMPT, reply_markup=sleep_tz_keyboard())

    elif data.startswith("sl:tz:"):
        try:
            offset = int(data.rsplit(":", 1)[1])
        except ValueError:
            return
        store.register(chat.id, chat.title or "", chat.type)
        store.set_sleep(chat.id, True, offset)
        await bot.send_message(chat.id, SLEEP_ON_TEXT.format(label=sleep_tz_label(offset), window=sleep_window_text(chat.id)))

    elif data.startswith("sl:c:"):
        try:
            index = int(data.rsplit(":", 1)[1])
            spec = make_zone_spec(index)
        except (ValueError, IndexError):
            return
        await enable_sleep(chat, context, spec)

    elif data == "sl:man":
        await ask_typed(chat, context, update.effective_user, "gmt", ASK_GMT_TEXT, ctx="sleep")

    elif data == "sl:win":
        store.register(chat.id, chat.title or "", chat.type)
        await ask_typed(chat, context, update.effective_user, "window", ASK_WINDOW_TEXT)

    elif data == "menu:int":
        store.register(chat.id, chat.title or "", chat.type)
        await bot.send_message(
            chat.id,
            INTERVAL_MENU_TEXT.format(current=interval_phrase(store.get_interval(chat.id))),
            reply_markup=interval_menu_keyboard(),
        )

    elif data.startswith("int:set:"):
        try:
            minutes = int(data.rsplit(":", 1)[1])
        except ValueError:
            return
        if parse_minutes(str(minutes)) is None:
            return
        await apply_interval(chat, context, minutes)

    elif data == "int:custom":
        store.register(chat.id, chat.title or "", chat.type)
        await ask_typed(chat, context, update.effective_user, "interval", ASK_INTERVAL_TEXT, ik=None)

    elif data.startswith("ik:c:"):
        try:
            index = int(data.rsplit(":", 1)[1])
        except ValueError:
            return
        if not (0 <= index < len(ADHKAR)):
            return
        await ask_typed(chat, context, update.effective_user, "interval", ASK_INTERVAL_TEXT, ik=index)

    elif data == "sl:off":
        store.register(chat.id, chat.title or "", chat.type)
        store.set_sleep(chat.id, False)
        await bot.send_message(chat.id, SLEEP_OFF_TEXT)

    elif data == "menu:daily":
        store.register(chat.id, chat.title or "", chat.type)
        await bot.send_message(chat.id, "🌅🌙 أذكار الصباح والمساء: اختر ما تريد:", reply_markup=daily_menu_keyboard(chat.id))

    elif data == "menu:fast":
        store.register(chat.id, chat.title or "", chat.type)
        await bot.send_message(chat.id, "🌙🌕 تذكير الصيام: يصل مساء اليوم السابق للصيام. اختر ما تريد:", reply_markup=fast_menu_keyboard(chat.id))

    elif data.startswith("fs:"):
        await on_fast_button(update, context, data)

    elif data == "menu:msg":
        await start_owner_message(chat, context, update.effective_user)

    elif data == "msg:cancel":
        context.application.bot_data.get("await_owner_msg", {}).pop((chat.id, update.effective_user.id), None)
        await bot.send_message(chat.id, "أُلغي. لم يُرسل شيء.")

    elif data.startswith("dz:"):
        await on_daily_button(update, context, data)

    elif data == "pz:toggle":
        store.register(chat.id, chat.title or "", chat.type)
        paused = not store.is_paused(chat.id)
        store.set_paused(chat.id, paused)
        await bot.send_message(
            chat.id,
            PAUSED_TEXT if paused else RESUMED_TEXT,
            reply_markup=main_menu_keyboard(chat.id),
        )

    elif data.startswith("ik:a:"):
        try:
            index = int(data.rsplit(":", 1)[1])
        except ValueError:
            return
        if not (0 <= index < len(ADHKAR)):
            return
        text = f"اخترت: «{short(ADHKAR[index])}»\n\n{CHOOSE_INTERVAL_PROMPT}"
        await bot.send_message(chat.id, text, reply_markup=interval_keyboard(index))

    elif data.startswith("ik:i:"):
        parts = data.split(":")
        try:
            index, minutes = int(parts[2]), int(parts[3])
        except (IndexError, ValueError):
            return
        if not (0 <= index < len(ADHKAR)) or minutes not in INTERVAL_CHOICES:
            return
        store.register(chat.id, chat.title or "", chat.type)
        store.set_ikhtiyar(chat.id, index, minutes)
        schedule_for_chat(context.application, chat.id, replace=True)
        await bot.send_message(chat.id, IKHTIYAR_DONE.format(dhikr=ADHKAR[index], every=interval_phrase(minutes)))


async def on_daily_button(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    """أزرار أذكار الصباح والمساء: dz:<s|m>:<الإجراء>[:وسيط]"""
    query = update.callback_query
    chat = update.effective_chat
    bot = context.bot
    parts = data.split(":")
    if len(parts) == 3 and parts[1] == "media" and parts[2] in ("on", "off"):
        store.register(chat.id, chat.title or "", chat.type)
        store.set_daily_media(chat.id, parts[2] == "on")
        await bot.send_message(chat.id, "✅ الصورة والتسجيل مع أذكار الصباح والمساء " + ("مفعّلان." if parts[2] == "on" else "ملغيان؛ سيصل النص وحده. يمكنك إعادتهما من إعدادات أذكار الصباح والمساء."),
                               reply_markup=daily_menu_keyboard(chat.id))
        return
    if len(parts) < 3 or parts[1] not in DAILY_KINDS:
        return
    kind, action = parts[1], parts[2]
    arg = parts[3] if len(parts) > 3 else None
    store.register(chat.id, chat.title or "", chat.type)

    if action == "go":   # قراءة الأذكار واحداً واحداً
        try:
            index = int(arg)
        except (TypeError, ValueError):
            return
        items = load_daily_items(kind)
        text = render_daily_item(kind, index)
        if text is None:
            return
        markup = reading_markup(kind, index, len(items))
        try:
            # الرسالة التلقائية قد تكون صورة بنص مرفق (caption)، فتُعدَّل بالـcaption لا بالـtext
            if getattr(query.message, "photo", None) or getattr(query.message, "caption", None):
                await query.edit_message_caption(caption=text, reply_markup=markup)
            else:
                await query.edit_message_text(text, reply_markup=markup)
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                logger.warning("تعذّر تحديث رسالة الأذكار: %s", exc)
        return

    if action == "menu":
        await bot.send_message(chat.id, daily_status_text(chat.id, kind), reply_markup=daily_kind_keyboard(chat.id, kind))

    elif action == "on":
        if not load_daily_items(kind):
            await bot.send_message(chat.id, NO_CONTENT_TEXT)
        elif store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=country_keyboard(f"dz:{kind}:c", f"dz:{kind}:man"))
        else:
            await bot.send_message(chat.id, "🕒 اختر وقت الإرسال:", reply_markup=daily_time_keyboard(kind, chat.id))

    elif action == "off":
        store.set_daily(chat.id, kind, on=False)
        schedule_daily(context.application, chat.id)
        await bot.send_message(chat.id, f"✅ تم تعطيل {DAILY_KINDS[kind][1]}.", reply_markup=daily_kind_keyboard(chat.id, kind))

    elif action == "zone":
        await bot.send_message(chat.id, "🌍 اختر دولتك:", reply_markup=country_keyboard(f"dz:{kind}:c", f"dz:{kind}:man"))

    elif action == "c":   # اختيار الدولة
        try:
            spec = make_zone_spec(int(arg))
        except (TypeError, ValueError, IndexError):
            return
        label = await apply_tz(chat, context, spec, manual_cb=f"dz:{kind}:man")
        if label is None:
            return
        cfg = store.get_daily(chat.id, kind)
        if cfg["time"]:
            await bot.send_message(chat.id, f"✅ تم اختيار {label}.", reply_markup=daily_kind_keyboard(chat.id, kind))
        else:
            await bot.send_message(chat.id, "🕒 اختر وقت الإرسال:", reply_markup=daily_time_keyboard(kind, chat.id))

    elif action == "man":
        await ask_typed(chat, context, update.effective_user, "gmt", ASK_GMT_TEXT, ctx="daily", kind=kind)

    elif action == "time":
        await bot.send_message(chat.id, "🕒 اختر وقت الإرسال:", reply_markup=daily_time_keyboard(kind, chat.id))

    elif action == "t":   # وقت جاهز مثل 0600، أو asr = بعد العصر بساعة
        if store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=country_keyboard(f"dz:{kind}:c", f"dz:{kind}:man"))
            return
        if arg == "asr":
            if kind == "m" and capital_for_spec(store.get_tz_spec(chat.id, "daily")):
                await finish_daily_enable(chat, context, kind, None, asr=True)
            else:
                await bot.send_message(chat.id, "تحديد العاصمة يتطلب اختيار دولة من القائمة.", reply_markup=country_keyboard(f"dz:{kind}:c", f"dz:{kind}:man"))
            return
        parsed = parse_time(f"{arg[:2]}:{arg[2:]}") if arg and len(arg) == 4 else None
        if not parsed:
            return
        await finish_daily_enable(chat, context, kind, format_time(*parsed))

    elif action == "custom":
        if store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=country_keyboard(f"dz:{kind}:c", f"dz:{kind}:man"))
            return
        await ask_typed(chat, context, update.effective_user, "time", "✍️ اكتب الوقت بنظام 24 ساعة، مثل 06:30 أو 18:15.", kind=kind)

    elif action == "open":
        await open_daily_now(chat, context, kind)

    elif action == "aud":   # التسجيل الكامل عند الطلب فقط
        entry = owner_store.audio(kind)
        if not entry:
            await bot.send_message(chat.id, "لا يوجد تسجيل لهذا القسم بعد.")
            return
        try:
            await send_media_by_id(bot, chat.id, entry)
        except TelegramError as exc:
            logger.warning("تعذّر إرسال التسجيل إلى %s: %s", chat.id, sanitize(exc))
            await bot.send_message(chat.id, "تعذّر إرسال التسجيل الآن.")
            await notify_owner(bot, f"⚠️ تعذّر إرسال تسجيل {DAILY_KINDS[kind][1]} إلى {chat_label(chat.id)}: {str(exc)[:200]}. قد يلزم رفعه من جديد.", key=f"aud:{kind}", gap=3600)


async def finish_fast_enable(chat, context, kind, time_str):
    store.register(chat.id, chat.title or "", chat.type)
    store.set_fast(chat.id, kind, on=True, time_str=time_str)
    schedule_fast(context.application, chat.id)
    tz = store.get_daily_tz(chat.id)
    title = FAST_KINDS[kind][0]
    await context.bot.send_message(
        chat.id, f"✅ تم تفعيل تذكير صيام {title}: يصل مساء اليوم السابق للصيام الساعة {time_str} ({tz[1]}).\nيمكنك إلغاءه في أي وقت من /siyam.",
        reply_markup=fast_kind_keyboard(chat.id, kind))


async def on_fast_button(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    """أزرار تذكير الصيام: fs:<f|w>:<الإجراء>[:وسيط] وfs:img:<on|off>"""
    chat, bot = update.effective_chat, context.bot
    parts = data.split(":")
    if len(parts) < 3:
        return
    store.register(chat.id, chat.title or "", chat.type)
    if parts[1] == "img":
        store.set_fast_images(chat.id, parts[2] == "on")
        await bot.send_message(chat.id, "✅ الصور مع التذكير " + ("مفعّلة." if parts[2] == "on" else "ملغاة؛ سيصل النص وحده."),
                               reply_markup=fast_menu_keyboard(chat.id))
        return
    if parts[1] == "all" and parts[2] == "stop":
        for k_ in FAST_KINDS:
            store.set_fast(chat.id, k_, on=False)
        schedule_fast(context.application, chat.id)
        await bot.send_message(chat.id, "✅ تم إيقاف تذكير الصيام. يمكنك تفعيله من جديد في أي وقت من /siyam.",
                               reply_markup=fast_menu_keyboard(chat.id))
        return
    if parts[1] not in FAST_KINDS:
        return
    kind, action = parts[1], parts[2]
    arg = parts[3] if len(parts) > 3 else None
    zones = lambda: country_keyboard(f"fs:{kind}:c", f"fs:{kind}:man")
    if action == "menu":
        await bot.send_message(chat.id, fast_status_text(chat.id, kind), reply_markup=fast_kind_keyboard(chat.id, kind))
    elif action == "on":
        if store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=zones())
        else:
            await bot.send_message(chat.id, "🕒 اختر وقت وصول التذكير (مساء اليوم السابق للصيام):", reply_markup=fast_time_keyboard(kind))
    elif action == "off":
        store.set_fast(chat.id, kind, on=False)
        schedule_fast(context.application, chat.id)
        await bot.send_message(chat.id, f"✅ تم تعطيل تذكير صيام {FAST_KINDS[kind][0]}.", reply_markup=fast_kind_keyboard(chat.id, kind))
    elif action == "adj" and kind == "w":
        cur = store.hijri_adj(chat.id)
        new = max(-1, min(1, cur + (1 if arg == "up" else -1)))
        store.set_hijri_adj(chat.id, new)
        await bot.send_message(chat.id, "✅ تم تعديل التاريخ.\n" + fast_status_text(chat.id, kind), reply_markup=fast_kind_keyboard(chat.id, kind))
    elif action == "zone":
        await bot.send_message(chat.id, "🌍 اختر دولتك:", reply_markup=zones())
    elif action == "c":
        try:
            spec = make_zone_spec(int(arg))
        except (TypeError, ValueError, IndexError):
            return
        label = await apply_tz(chat, context, spec, manual_cb=f"fs:{kind}:man")
        if label is None:
            return
        if store.get_fast(chat.id, kind)["time"]:
            await bot.send_message(chat.id, f"✅ تم اختيار {label}.", reply_markup=fast_kind_keyboard(chat.id, kind))
        else:
            await bot.send_message(chat.id, "🕒 اختر وقت وصول التذكير:", reply_markup=fast_time_keyboard(kind))
    elif action == "man":
        await ask_typed(chat, context, update.effective_user, "gmt", ASK_GMT_TEXT, ctx="fast", kind=kind)
    elif action == "time":
        await bot.send_message(chat.id, "🕒 اختر وقت وصول التذكير:", reply_markup=fast_time_keyboard(kind))
    elif action == "t":
        if store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=zones())
            return
        parsed = parse_time(f"{arg[:2]}:{arg[2:]}") if arg and len(arg) == 4 else None
        if not parsed:
            return
        await finish_fast_enable(chat, context, kind, format_time(*parsed))
    elif action == "custom":
        if store.get_daily_tz(chat.id) is None:
            await bot.send_message(chat.id, "🌍 اختر دولتك أولاً:", reply_markup=zones())
            return
        await ask_typed(chat, context, update.effective_user, "ftime", "✍️ اكتب الوقت بنظام 24 ساعة، مثل 19:30.", kind=kind)


def _adder_fields(user):
    """حقول من أضاف البوت: المعرّف والاسم الأول واسم المستخدم إن وجد."""
    if user is None:
        return {"id": None, "first_name": None, "username": None}
    return {
        "id": getattr(user, "id", None),
        "first_name": getattr(user, "first_name", None),
        "username": getattr(user, "username", None),
    }


def record_bot_addition(chat, actor):
    """يضيف سطراً تراكمياً إلى bot_additions.json: من أضاف البوت ومتى. لا يرفع استثناءً أبداً."""
    try:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "chat_id": chat.id,
            "chat_type": getattr(chat, "type", None),
            "chat_title": getattr(chat, "title", None) or getattr(chat, "full_name", None) or getattr(chat, "username", None) or "",
            "added_by": _adder_fields(actor),
        }
        entries = []
        if os.path.exists(ADDITIONS_FILE):
            try:
                with open(ADDITIONS_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    entries = loaded
            except Exception:
                entries = []
        entries.append(entry)
        fd, tmp_path = tempfile.mkstemp(dir=DATA_DIR, prefix=".additions_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=1)
            os.replace(tmp_path, ADDITIONS_FILE)
        except Exception:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
            raise
        logger.info("سُجّل من أضاف البوت في %s: %s (%s)", chat.id, entry["added_by"]["first_name"], entry["added_by"]["id"])
        return entry
    except Exception as exc:
        logger.warning("تعذر تسجيل من أضاف البوت في %s: %s", getattr(chat, "id", "?"), exc)
        return None


def adder_label(user):
    """نص قصير لمن أضاف البوت: الاسم (المعرّف) مع اسم المستخدم إن وجد."""
    if user is None:
        return "غير معروف"
    name = (getattr(user, "first_name", None) or "").strip() or "غير معروف"
    if getattr(user, "username", None):
        name = f"{name} @{user.username}"
    return f"{name} ({getattr(user, 'id', '?')})"


async def on_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إضافة البوت إلى مجموعة: الصورة + رسالة الشرح + قائمة الأزرار + بدء التذكير."""
    message = update.effective_message
    if not message or not message.new_chat_members:
        return
    bot_id = context.bot.id
    for member in message.new_chat_members:
        if member.id == bot_id:
            chat = update.effective_chat
            if chat is None or chat.type == "channel":
                return          # القنوات لها معالجها المستقل on_channel_added، وبلا ترحيب داخل القناة
            actor = message.from_user
            if store.register(chat.id, chat.title or "", chat.type):
                record_bot_addition(chat, actor)
                schedule_for_chat(context.application, chat.id)
                await notify_owner(context.bot, f"➕ أُضيف البوت: {chat_label(chat.id)} — بواسطة {adder_label(actor)}")
                await send_welcome(context.bot, chat.id)
            break


async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """متابعة حالة البوت نفسه: تسجيله عند إضافته، وإلغاء التذكير عند طرده أو حظره."""
    change = update.my_chat_member
    chat = change.chat
    active = (ChatMember.MEMBER, ChatMember.ADMINISTRATOR, ChatMember.OWNER)
    gone = (ChatMember.LEFT, ChatMember.BANNED)
    old_status = change.old_chat_member.status
    new_status = change.new_chat_member.status
    if new_status in active and old_status not in active:
        actor = change.from_user
        if store.register(chat.id, chat.title or "", chat.type):
            record_bot_addition(chat, actor)
            schedule_for_chat(context.application, chat.id)
            await notify_owner(context.bot, f"➕ أُضيف البوت: {chat_label(chat.id)} — بواسطة {adder_label(actor)}")
            await send_welcome(context.bot, chat.id)
    elif new_status in gone and old_status in active:
        logger.info("أُزيل البوت أو حُظر في %s — سأوقف التذكير", chat.id)
        forget_chat(context, chat.id)


# ============================== القنوات ==============================
# إعدادات كل قناة محفوظة بمعرّفها في chats_data.json، منفصلة تماماً عن محادثة المالك الخاصة.
# المالك (creator) يُبلَّغ مرة واحدة عند إضافة البوت إلى قناته، ويتحكم من الخاص بالأمر /qana أو زر «📢 إعدادات القنوات».

FAIL_STREAK_LIMIT = 5          # عدد الأخطاء المتتالية قبل فحص سبب المنع فعلياً
_fail_streak = {}              # chat_id -> عدد الأخطاء المتتالية (في الذاكرة فقط)


def _load_json_dict(path):
    """قراءة قاموس JSON من الملف، أو {} عند أي مشكلة. لا يرفع استثناءً."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json_dict(path, data):
    """كتابة قاموس JSON بكتابة آمنة (ملف مؤقت ثم os.replace)."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".ch_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def channels_registry():
    """سجل القنوات: {"<chat_id>": {"title", "username", "creator_id", "creator_name", "creator_username", "added_at"}}."""
    return _load_json_dict(CHANNELS_FILE)


def save_channels(reg):
    _save_json_dict(CHANNELS_FILE, reg)


def channels_for_user(user_id):
    """قنوات هذا المستخدم (التي أضاف البوت إليها) كقائمة (chat_id, info)."""
    out = []
    for cid, info in channels_registry().items():
        try:
            if int(info.get("creator_id") or 0) == int(user_id):
                out.append((int(cid), info))
        except (TypeError, ValueError):
            continue
    return sorted(out, key=lambda x: x[1].get("added_at") or "")


def has_private_chat(user_id):
    """هل بدأ هذا المستخدم البوت على الخاص؟ (أي يستطيع البوت مراسلته)."""
    if not user_id:
        return False
    entry = store.chats.get(store.key(user_id))
    return bool(entry) and entry.get("type") == "private"


CHAN_ADMIN_CACHE_SECONDS = 120   # تخزين مؤقت قصير لصلاحية مشرف القناة: لا نداء في كل ضغطة
_chan_admin_cache = {}           # (chat_id, user_id) -> (bool, time.monotonic())


def channel_creator_id(cid):
    """معرّف مالك القناة من channels.json، أو 0."""
    info = channels_registry().get(str(cid)) or {}
    try:
        return int(info.get("creator_id") or 0)
    except (TypeError, ValueError):
        return 0


async def is_channel_admin_live(bot, cid, user_id, force=False):
    """هل هذا المستخدم مشرف في القناة فعلاً؟ نداء حيّ إلى تيليجرام مع تخزين مؤقت قصير."""
    try:
        key = (int(cid), int(user_id))
    except (TypeError, ValueError):
        return False
    now = time.monotonic()
    hit = _chan_admin_cache.get(key)
    if hit and not force and now - hit[1] < CHAN_ADMIN_CACHE_SECONDS:
        return hit[0]
    ok = False
    try:
        admins = await bot.get_chat_administrators(chat_id=key[0])
        for member in admins or []:
            user = getattr(member, "user", None)
            if user is not None and int(getattr(user, "id", 0) or 0) == key[1]:
                ok = True
                break
    except TelegramError as exc:
        logger.warning("تعذّر قراءة مشرفي القناة %s: %s", cid, sanitize(exc))
        return hit[0] if hit else False   # تعذّر التحقق: نُبقي آخر نتيجة معروفة
    _chan_admin_cache[key] = (ok, now)
    return ok


async def can_manage_channel(bot, cid, user_id):
    """صاحب القناة (من السجل، بلا نداء) أو مشرف فيها (بنداء حيّ مخزّن مؤقتاً)."""
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        return False
    owner = channel_creator_id(cid)
    if owner and owner == uid:
        return True
    return await is_channel_admin_live(bot, cid, uid)


async def channels_for_user_live(bot, user_id):
    """قنوات هذا المستخدم التي يملكها أو هو مشرف فيها."""
    out = []
    for cid, info in channels_registry().items():
        try:
            cid_int = int(cid)
        except (TypeError, ValueError):
            continue
        if await can_manage_channel(bot, cid_int, user_id):
            out.append((cid_int, info))
    return sorted(out, key=lambda x: x[1].get("added_at") or "")


async def find_chat_creator(bot, chat_id):
    """مالك القناة (creator) عبر getChatAdministrators، أو None."""
    try:
        admins = await bot.get_chat_administrators(chat_id=chat_id)
    except TelegramError as exc:
        logger.warning("تعذر قراءة مشرفي %s: %s", chat_id, sanitize(exc))
        return None
    for member in admins or []:
        if getattr(member, "status", None) == ChatMember.OWNER:
            user = getattr(member, "user", None)
            if user is None:
                continue
            return {"id": user.id, "first_name": user.first_name or "", "username": user.username or ""}
    return None


def channel_owner_dm(title):
    """رسالة تعريف واحدة لمالك القناة (ليست تنبيه عطل)."""
    return (
        f"📢 أضفتُ قناتك «{title}» إلى بوت الأذكار.\n"
        "يمكنك ضبط تذكيرات القناة من هنا، في محادثتك الخاصة معي: اضغط زر «📢 إعدادات القنوات» أو أرسل /qana.\n"
        "إعدادات القناة منفصلة تماماً عن تذكيراتك الخاصة.\n"
        "(قد تتكرر هذه الرسالة مرة كل يوم حتى توقفها بالزر أدناه.)"
    )


def channel_dm_markup(cid):
    """زر واحد فقط تحت رسالة التعريف: إيقاف هذه الرسالة (لا زر للإعدادات هنا)."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🔕 إيقاف هذه الرسالة", callback_data=f"chm:{cid}"),
    ]])


async def announce_channel(bot, cid, info=None):
    """رسالة تعريف مالك القناة: أول مرة، ثم مرة كل 24 ساعة حتى يوقفها بالزر.
    يحفظ announced وannounced_ts وannounced_muted في channels.json."""
    reg = channels_registry()
    entry = dict(info if info is not None else (reg.get(str(cid)) or {}))
    if entry.get("announced_muted") is True:
        return False
    if entry.get("announced") is True and time.time() - int(entry.get("announced_ts") or 0) < INTRO_REPEAT_SECONDS:
        return False
    creator = entry.get("creator_id")
    if not creator or not has_private_chat(creator):
        return False
    title = entry.get("title") or chat_label(cid)
    try:
        await bot.send_message(chat_id=int(creator), text=channel_owner_dm(title),
                               reply_markup=channel_dm_markup(cid))
    except TelegramError as exc:
        logger.warning("تعذر إرسال رسالة تعريف القناة %s إلى %s: %s", cid, creator, sanitize(exc))
        return False
    entry["announced"] = True
    entry["announced_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    entry["announced_ts"] = int(time.time())
    reg[str(cid)] = entry
    save_channels(reg)
    logger.info("أُرسلت رسالة تعريف القناة %s إلى مالكها %s", cid, creator)
    return True


async def announce_pending_channels(bot):
    """تعريف مالكي القنوات: كل قناة لم تُعرَّف بعد، أو مرّت 24 ساعة على آخر تعريف، وما لم تُوقف."""
    reg = channels_registry()
    for cid in list(reg.keys()):
        entry = reg.get(cid) or {}
        await announce_channel(bot, int(cid), entry)


async def announce_channels_job(context: ContextTypes.DEFAULT_TYPE):
    """مهمة دورية (كل ساعة): تُرسل تعريف القنوات المستحقة فقط (مرة كل 24 ساعة)."""
    try:
        await announce_pending_channels(context.bot)
    except Exception as exc:
        logger.warning("تعذر تعريف القنوات: %s", exc)


async def channel_intro_mute(update: Update, context: ContextTypes.DEFAULT_TYPE, data):
    """زر «🔕 إيقاف هذه الرسالة» في رسالة تعريف القناة: يوقف التكرار نهائياً لتلك القناة."""
    query = update.callback_query
    user, chat = update.effective_user, update.effective_chat
    if query is None or user is None or chat is None or chat.type != "private":
        await query.answer()
        return
    parts = (data or "").split(":")
    cid = None
    if len(parts) > 1:
        try:
            cid = int(parts[1])
        except ValueError:
            cid = None
    if cid is None:
        await query.answer()
        return
    reg = channels_registry()
    entry = dict(reg.get(str(cid)) or {})
    try:
        mine = int(entry.get("creator_id") or 0) == int(user.id)
    except (TypeError, ValueError):
        mine = False
    if not mine:
        await query.answer("هذه القناة ليست لك.", show_alert=True)
        return
    entry["announced_muted"] = True
    entry["announced"] = True
    entry["announced_ts"] = int(time.time())
    reg[str(cid)] = entry
    save_channels(reg)
    await query.answer()
    await context.bot.send_message(chat.id, "🔕 تم. لن أرسل رسالة التعريف لهذه القناة بعد الآن.")


async def register_channel(bot, chat):
    """يسجّل القناة ومالكها، ويرسل للمالك على الخاص إن كان قد بدأ البوت."""
    creator = await find_chat_creator(bot, chat.id)
    reg = channels_registry()
    entry = dict(reg.get(str(chat.id)) or {})
    entry["title"] = getattr(chat, "title", None) or entry.get("title") or ""
    entry["username"] = getattr(chat, "username", None) or entry.get("username") or ""
    entry["chat_type"] = getattr(chat, "type", None) or entry.get("chat_type") or ""
    entry.setdefault("added_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if creator:
        entry["creator_id"] = creator["id"]
        entry["creator_name"] = creator.get("first_name") or ""
        entry["creator_username"] = creator.get("username") or ""
    reg[str(chat.id)] = entry
    save_channels(reg)
    logger.info("سُجّلت القناة %s (المالك %s)", chat.id, entry.get("creator_id"))
    await announce_channel(bot, chat.id, entry)   # رسالة تعريف واحدة، لا تتكرر
    return entry


async def on_channel_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إضافة البوت إلى قناة: تسجيلها ومراسلة مالكها. لا يمسّ معالج المجموعات."""
    change = getattr(update, "my_chat_member", None)
    if change is None:
        return
    chat = getattr(change, "chat", None)
    if chat is None or getattr(chat, "type", "") != "channel":
        return
    active = (ChatMember.MEMBER, ChatMember.ADMINISTRATOR, ChatMember.OWNER)
    if change.new_chat_member.status not in active or change.old_chat_member.status in active:
        return
    await register_channel(context.bot, chat)


def channel_mode_text(cid):
    """نوع تذكير القناة: جمعة / ذكر محدد / عادي."""
    mode = store.get_mode(cid)
    if mode == MODE_JUM3A:
        return "وضع الجمعة"
    if mode == MODE_IKHTIYAR:
        index = store.chats.get(store.key(cid), {}).get("chosen")
        if isinstance(index, int) and 0 <= index < len(ADHKAR):
            return f"ذكر محدد: «{short(ADHKAR[index])}» كل {interval_phrase(store.get_interval(cid))}"
        return "ذكر محدد"
    return "الوضع العادي"


def channel_tz_text(cid):
    """سطر الدولة في شاشة القناة: الدولة التي اختارها المالك، أو الافتراضي مكة بوضوح."""
    spec = store.get_tz_spec(cid, "daily")
    if spec is None:
        return "مكة المكرمة GMT+3 (افتراضي، لم تُختر دولة بعد)"
    return spec_label(spec) or "غير معروفة"


def sleep_state_text(cid):
    """حالة وقت النوم في قناة: «مفعّل من 11 ليلاً إلى 6 صباحاً» أو «متوقف»."""
    if store.get_sleep_tz(cid) is None:
        return "متوقف"
    return "مفعّل " + sleep_window_text(cid)


def channel_adhkar_markup(cid):
    """قائمة الأذكار لاختيار ذكر محدد في قناة (مع رجوع إلى شاشة القناة)."""
    rows = [[InlineKeyboardButton(short(dhikr), callback_data=f"ch:ika:{cid}:{i}")]
            for i, dhikr in enumerate(ADHKAR)]
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    return InlineKeyboardMarkup(rows)


def channel_interval_markup(cid, index):
    """مدد التكرار للذكر المختار في قناة (مع رجوع إلى شاشة القناة)."""
    rows = [[InlineKeyboardButton(interval_phrase(m), callback_data=f"ch:iki:{cid}:{index}:{m}")]
            for m in INTERVAL_CHOICES]
    rows.append([InlineKeyboardButton("مدة أخرى ✍️", callback_data=f"ch:ikic:{cid}:{index}")])
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    return InlineKeyboardMarkup(rows)


def channel_daily_hours_markup(cid, kind):
    """24 ساعة كأزرار لوقت الصباح أو المساء في قناة (لا كتابة أبداً داخل القناة)."""
    buttons = [InlineKeyboardButton(f"{h:02d}:00", callback_data=f"ch:tv:{cid}:{kind}:{h:02d}")
               for h in range(24)]
    rows = [buttons[i:i + 4] for i in range(0, 24, 4)]
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    return InlineKeyboardMarkup(rows)


def channel_fast_hours_markup(cid, kind=None):
    """24 ساعة كأزرار لوقت تذكير الصيام في قناة (لكل نوع إن حُدّد)."""
    tag = f":{kind}" if kind in FAST_KINDS else ""
    buttons = [InlineKeyboardButton(f"{h:02d}:00", callback_data=f"ch:fsv:{cid}{tag}:{h:02d}")
               for h in range(24)]
    rows = [buttons[i:i + 4] for i in range(0, 24, 4)]
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    return InlineKeyboardMarkup(rows)


def channel_fast_time_markup(cid, kind=None):
    """أوقات جاهزة لتذكير الصيام + «وقت آخر» بأزرار الساعات (لكل نوع إن حُدّد)."""
    tag = f":{kind}" if kind in FAST_KINDS else ""
    rows = [[InlineKeyboardButton(t, callback_data=f"ch:fsv:{cid}{tag}:{t}")] for t in FAST_PRESETS]
    rows.append([InlineKeyboardButton("وقت آخر 🕘", callback_data=f"ch:fsx:{cid}{tag}")])
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    return InlineKeyboardMarkup(rows)


def channel_sleep_panel(cid):
    """شاشة وقت النوم لقناة: نص ولوحة."""
    on = store.get_sleep_tz(cid) is not None
    if on:
        text = (f"😴 وقت النوم في هذه القناة: مفعّل {sleep_window_text(cid)} "
                f"({store.get_sleep_label(cid)}).\nسيتوقف التذكير خلال هذه الساعات ثم يستأنف وحده.")
        first = [InlineKeyboardButton("تعطيل ❌", callback_data=f"ch:slx:{cid}")]
    else:
        text = ("😴 وقت النوم في هذه القناة: متوقف.\n"
                f"الدولة الحالية للقناة: {channel_tz_text(cid)}.\n"
                "عند تفعيله يتوقف التذكير ليلاً ثم يستأنف وحده: اختر دولة، أو اكتب ساعات النوم بنفسك.")
        first = [InlineKeyboardButton("تفعيل ✅", callback_data=f"ch:slp:{cid}")]
    rows = [first,
            [InlineKeyboardButton("🌍 اختيار الدولة", callback_data=f"ch:slz:{cid}")],
            [InlineKeyboardButton("GMT يدوي ✍️", callback_data=f"ch:slm:{cid}")],
            [InlineKeyboardButton("تحديد ساعات النوم ✍️", callback_data=f"ch:slc:{cid}")],
            [InlineKeyboardButton("من 11 ليلاً إلى 6 صباحاً", callback_data=f"ch:slw:{cid}:23:6")],
            [InlineKeyboardButton("من 12 ليلاً إلى 5 صباحاً", callback_data=f"ch:slw:{cid}:0:5")],
            [InlineKeyboardButton("من 10 ليلاً إلى 5 صباحاً", callback_data=f"ch:slw:{cid}:22:5")],
            [InlineKeyboardButton("من 1 بعد منتصف الليل إلى 6", callback_data=f"ch:slw:{cid}:1:6")],
            [InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")]]
    return text, InlineKeyboardMarkup(rows)


def daily_time_line(cid, kind, off_text="متوقف"):
    """سطر وقت الصباح أو المساء: «مفعّل 07:00» أو «بعد أذان العصر بساعة» أو نص التوقف (يختلف بين القناة والخاص)."""
    cfg = store.get_daily(cid, kind)
    if cfg["on"] and cfg.get("asr"):
        return "مفعّل بعد أذان العصر بساعة"
    if cfg["on"] and cfg["time"]:
        return f"مفعّل {cfg['time']}"
    return off_text


def fast_state_text(cid):
    """حالة تذكير الصيام في قناة: «مفعّل HH:MM» أو «متوقف»."""
    times = []
    for kind in FAST_KINDS:
        cfg = store.get_fast(cid, kind)
        if cfg["on"] and cfg["time"]:
            times.append(cfg["time"])
    return ("مفعّل " + "، ".join(sorted(set(times)))) if times else "متوقف"


def channel_title(cid):
    """اسم القناة كما يُعرض في الرسائل: من سجل القنوات، أو تسمية واضحة بمعرّفها إن لم تُسجَّل بعد."""
    info = channels_registry().get(str(cid), {})
    title = (info.get("title") or "").strip()
    if title:
        return title
    return f"قناة بمعرّف {cid}"


def channel_panel(cid):
    """نص ولوحة إعدادات قناة واحدة (من الخاص)."""
    title = channel_title(cid)
    paused = store.is_paused(cid)
    ds = store.get_daily(cid, "s")
    dm = store.get_daily(cid, "m")
    text = (
        f"⚙️ إعدادات القناة: {title}\n"
        f"• المدة: {interval_phrase(store.get_interval(cid))}\n"
        f"• النوع: {channel_mode_text(cid)}\n"
        f"• التذكير: {'موقوف مؤقتاً' if paused else 'يعمل'}\n"
        f"• الدولة: {channel_tz_text(cid)}\n"
        f"• الصباح: {daily_time_line(cid, 's')}\n"
        f"• المساء: {daily_time_line(cid, 'm')}\n"
        f"• الصيام: {fast_state_text(cid)}\n"
        f"• وقت النوم: {sleep_state_text(cid)}"
    )
    rows = [
        [InlineKeyboardButton("⏱️ متى يتكرر الذكر", callback_data=f"ch:ip:{cid}")],
        [InlineKeyboardButton("▶️ استئناف التذكير" if paused else "⏸️ إيقاف مؤقت", callback_data=f"ch:pz:{cid}")],
        [InlineKeyboardButton("وضع الجمعة", callback_data=f"ch:md:{cid}:j"),
         InlineKeyboardButton("الوضع العادي", callback_data=f"ch:md:{cid}:n")],
        [InlineKeyboardButton("اختيار ذكر محدد", callback_data=f"ch:ik:{cid}"),
         InlineKeyboardButton("وقت النوم", callback_data=f"ch:sl:{cid}")],
        [InlineKeyboardButton("إيقاف الصباح" if ds["on"] else "تشغيل الصباح", callback_data=f"ch:ds:{cid}"),
         InlineKeyboardButton("إيقاف المساء" if dm["on"] else "تشغيل المساء", callback_data=f"ch:dm:{cid}")],
        [InlineKeyboardButton("🕒 وقت الصباح", callback_data=f"ch:ts:{cid}"),
         InlineKeyboardButton("🕒 وقت المساء", callback_data=f"ch:tm:{cid}")],
        [InlineKeyboardButton("📖 افتح الصباح الآن", callback_data=f"ch:dop:{cid}:s"),
         InlineKeyboardButton("📖 افتح المساء الآن", callback_data=f"ch:dop:{cid}:m")],
        [InlineKeyboardButton("🎧🖼️ الصورة والتسجيل: " + ("مفعّلان (اضغط للإلغاء)" if store.daily_media(cid) else "ملغيان (اضغط للتفعيل)"),
                              callback_data=f"ch:dmd:{cid}")],
        [InlineKeyboardButton("🌙 تذكير الصيام", callback_data=f"ch:fs:{cid}"),
         InlineKeyboardButton("🕒 وقت الصيام", callback_data=f"ch:fst:{cid}")],
        [InlineKeyboardButton("🌍 الدولة", callback_data=f"ch:tz:{cid}"),
         InlineKeyboardButton("✉️ راسل المالك", callback_data=f"ch:msg:{cid}")],
        [InlineKeyboardButton("↩️ رجوع إلى القنوات", callback_data="ch:list")],
    ]
    return text, InlineKeyboardMarkup(rows)


def channel_interval_panel(cid):
    """شاشة مدة التكرار داخل رسالة إعدادات القناة نفسها: أزرار جاهزة + وقت مخصص."""
    current = interval_phrase(store.get_interval(cid))
    text = (f"⏱️ متى يتكرر الذكر في قناة «{channel_title(cid)}»؟\n"
            f"الآن: {current}.\n"
            "اختر مدة جاهزة، أو «وقت مخصص» لتكتب أي عدد من 1 إلى 100000، أو ارجع إلى إعدادات القناة.")
    presets = [InlineKeyboardButton(interval_phrase(m).replace("كل ", "") if m != 1 else "كل دقيقة",
                                    callback_data=f"ch:in:{cid}:{m}")
               for m in (1, 5, 10, 30, 60)]
    rows = [presets[:3], presets[3:],
            [InlineKeyboardButton("وقت مخصص ✍️", callback_data=f"ch:inc:{cid}")],
            [InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")]]
    return text, InlineKeyboardMarkup(rows)


def fast_kind_line(cid, kind):
    """سطر حالة نوع صيام (خاص أو قناة): «مفعّل 18:00» أو «مفعّل (بلا وقت)» أو «غير مفعّل»."""
    cfg = store.get_fast(cid, kind)
    if not cfg["on"]:
        return "غير مفعّل"
    return f"مفعّل {cfg['time']}" if cfg["time"] else "مفعّل (بلا وقت)"


def channel_fast_panel(cid):
    """لوحة تذكير الصيام لقناة: لكل نوع تفعيل ووقت، مع الصور وتعديل التاريخ."""
    rows = []
    for kind in FAST_KINDS:
        title, icon = FAST_KINDS[kind]
        rows.append([InlineKeyboardButton(f"{icon} {title}: {fast_kind_line(cid, kind)}",
                                          callback_data=f"ch:fsk:{cid}:{kind}")])
        rows.append([InlineKeyboardButton(f"🕒 وقت {title}", callback_data=f"ch:fsm:{cid}:{kind}")])
    adj = store.hijri_adj(cid)
    adj_txt = {1: "متأخر يوماً", -1: "متقدم يوماً"}.get(adj, "بلا تعديل")
    rows.append([InlineKeyboardButton("◀️ تقديم يوم (أبكر)", callback_data=f"ch:fsa:{cid}:up"),
                 InlineKeyboardButton("تأخير يوم (أبعد) ▶️", callback_data=f"ch:fsa:{cid}:dn")])
    for kind in FAST_KINDS:
        on = store.fast_images_for(cid, kind)
        rows.append([InlineKeyboardButton(
            f"🖼️ صور {FAST_KINDS[kind][0]}: " + ("مفعّلة (اضغط للإلغاء)" if on else "ملغاة (اضغط للتفعيل)"),
            callback_data=f"ch:fsik:{cid}:{kind}")])
    rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
    text = (f"🌙🌕 تذكير الصيام في قناة «{channel_title(cid)}»:\n"
            f"• الاثنين والخميس: {fast_kind_line(cid, 'f')}\n"
            f"• الأيام البيض: {fast_kind_line(cid, 'w')}\n"
            f"• تعديل التاريخ: {adj_txt}\n"
            "اضغط النوع لتفعيله أو تعطيله:")
    return text, InlineKeyboardMarkup(rows)


async def show_channel_panel(bot, chat_id, cid, prefix="", panel_id=None):
    """يعرض لوحة القناة: يعدّل رسالة اللوحة نفسها إن عُرفت (فلا تتراكم)، وإلا يرسل واحدة."""
    text, markup = channel_panel(cid)
    body = (prefix + "\n" if prefix else "") + text
    if isinstance(panel_id, int):
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=panel_id, text=body, reply_markup=markup)
            return
        except TelegramError:
            pass
    await bot.send_message(chat_id, body, reply_markup=markup)


async def edit_panel(query, chat_id, text, markup):
    """يعدّل رسالة اللوحة نفسها إن أمكن (فلا تتراكم رسائل)، وإلا يرسل رسالة واحدة."""
    try:
        await query.edit_message_text(text, reply_markup=markup)
    except BadRequest as exc:
        if "not modified" in str(exc).lower():
            return
        await query.bot.send_message(chat_id, text, reply_markup=markup)


def channels_list_markup_from(entries):
    if not entries:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(info.get("title") or str(cid), callback_data=f"ch:op:{cid}")]
                                 for cid, info in entries])


async def cmd_channels(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /qana: قائمة قنوات المستخدم وإعداداتها."""
    user, chat = update.effective_user, update.effective_chat
    if user is None or chat is None or chat.type != "private":
        return
    markup = channels_list_markup_from(await channels_for_user_live(context.bot, user.id))
    if markup is None:
        await context.bot.send_message(
            chat.id, "لا توجد قنوات مسجّلة باسمك بعد. أضفني مشرفاً إلى قناتك ثم اكتب /qana.")
        return
    await context.bot.send_message(chat.id, "📢 قنواتك — اختر واحدة لضبط إعداداتها:", reply_markup=markup)


async def channel_button(update: Update, context: ContextTypes.DEFAULT_TYPE, data):
    """أزرار إعدادات القنوات (ch:...) — من الخاص فقط، لصاحب القناة أو مشرف فيها (can_manage_channel)."""
    query = update.callback_query
    user, chat = update.effective_user, update.effective_chat
    bot = context.bot
    if query is None or user is None or chat is None or chat.type != "private":
        await query.answer()
        return
    parts = (data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "list":
        markup = channels_list_markup_from(await channels_for_user_live(bot, user.id))
        await query.answer()
        if markup is None:
            await bot.send_message(chat.id, "لا توجد قنوات مسجّلة باسمك بعد.")
        else:
            await bot.send_message(chat.id, "📢 قنواتك — اختر واحدة:", reply_markup=markup)
        return
    cid = None
    if len(parts) > 2:
        try:
            cid = int(parts[2])
        except ValueError:
            cid = None
    if cid is None:
        await query.answer()
        return
    info = channels_registry().get(str(cid)) or {}
    if not await can_manage_channel(bot, cid, user.id):   # صاحب القناة أو مشرف فيها فقط
        await query.answer("هذه القناة ليست لك.", show_alert=True)
        return
    await query.answer()
    store.register(cid, info.get("title") or "", "channel")   # القناة مسجّلة دائماً قبل التعديل
    if action == "ip":                      # مدة التكرار: تُعرض داخل رسالة اللوحة نفسها
        text, markup = channel_interval_panel(cid)
        await edit_panel(query, chat.id, text, markup)
        return
    if action == "dmd":                     # الصورة والتسجيل مع أذكار الصباح والمساء في القناة
        on = not store.daily_media(cid)
        store.set_daily_media(cid, on)
        text, markup = channel_panel(cid)
        note = "✅ الصورة والتسجيل " + ("مفعّلان." if on else "ملغيان؛ سيصل النص وحده.")
        await bot.send_message(chat.id, note + "\n" + text, reply_markup=markup)
        return
    if action == "dop" and len(parts) > 3 and parts[3] in DAILY_KINDS:   # افتح الأذكار الآن في القناة
        kind = parts[3]
        await send_channel_daily(bot, cid, kind)
        await bot.send_message(chat.id, f"✅ أُرسل {DAILY_KINDS[kind][1]} الآن إلى القناة.")
        return
    if action == "tva":                     # المساء بعد أذان العصر بساعة
        if not capital_for_spec(store.get_tz_spec(cid, "daily")):
            await bot.send_message(chat.id, "تحديد «بعد أذان العصر بساعة» يحتاج دولة من القائمة أولاً:",
                                   reply_markup=country_keyboard(f"ch:zc:{cid}", f"ch:zm:{cid}"))
            return
        store.set_daily(cid, "m", on=True, time_str=None, asr=True)
        schedule_daily(context.application, cid)
        text, markup = channel_panel(cid)
        await bot.send_message(chat.id, "✅ تم: أذكار المساء تصل بعد أذان العصر بساعة.\n" + text, reply_markup=markup)
        return
    if action == "zm":                      # GMT يدوي لدولة القناة
        await ask_typed(chat, context, update.effective_user, "chgmt", ASK_GMT_TEXT, cid=cid)
        return
    if action == "msg":                     # راسل المالك بخصوص القناة
        await start_owner_message(chat, context, update.effective_user, note=f"قناة «{channel_title(cid)}»")
        return
    if action == "slz":                     # دولة وقت النوم للقناة
        await bot.send_message(chat.id, "🌍 اختر دولة وقت النوم لهذه القناة، أو اكتب الفرق يدوياً:",
                               reply_markup=country_keyboard(f"ch:slzc:{cid}", f"ch:slm:{cid}"))
        return
    if action == "slzc" and len(parts) > 3:
        try:
            spec = make_zone_spec(int(parts[3]))
        except (ValueError, IndexError):
            return
        if not zone_available(spec):
            await bot.send_message(chat.id, TZDATA_MISSING_TEXT.format(name=spec.get("label", "")),
                                   reply_markup=country_keyboard(f"ch:slzc:{cid}", f"ch:slm:{cid}"))
            return
        store.set_sleep_zone(cid, spec)
        text, markup = channel_sleep_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action == "slm":
        await ask_typed(chat, context, update.effective_user, "chgmt", ASK_GMT_TEXT, cid=cid, ctx="sleep")
        return
    if action == "slc":
        await ask_typed(chat, context, update.effective_user, "chwindow", ASK_WINDOW_TEXT, cid=cid)
        return
    if action == "fs":                      # لوحة تذكير الصيام: لكل نوع على حدة
        text, markup = channel_fast_panel(cid)
        await bot.send_message(chat.id, text, reply_markup=markup)
        return
    if action == "fsk" and len(parts) > 3 and parts[3] in FAST_KINDS:
        kind = parts[3]
        cur = store.get_fast(cid, kind)
        store.set_fast(cid, kind, on=not cur["on"], time_str=cur["time"] or DEFAULT_FAST_TIME)
        schedule_fast(context.application, cid)
        text, markup = channel_fast_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action == "fsm" and len(parts) > 3 and parts[3] in FAST_KINDS:
        await bot.send_message(chat.id, f"🕒 وقت تذكير {FAST_KINDS[parts[3]][0]}:",
                               reply_markup=channel_fast_time_markup(cid, parts[3]))
        return
    if action == "fsik" and len(parts) > 3 and parts[3] in FAST_KINDS:
        kind = parts[3]
        on = not store.fast_images_for(cid, kind)
        store.set_fast_images_for(cid, kind, on)
        text, markup = channel_fast_panel(cid)
        await bot.send_message(
            chat.id, (f"✅ صور {FAST_KINDS[kind][0]} " + ("مفعّلة." if on else "ملغاة؛ سيصل النص وحده.")) + "\n" + text,
            reply_markup=markup)
        return
    if action == "fsi":                     # الشكل القديم: مفتاح عام واحد
        on = not store.fast_images(cid)
        store.set_fast_images(cid, on)
        text, markup = channel_fast_panel(cid)
        await bot.send_message(chat.id, ("✅ الصور " + ("مفعّلة." if on else "ملغاة؛ سيصل النص وحده.")) + "\n" + text,
                               reply_markup=markup)
        return
    if action == "fsa" and len(parts) > 3 and parts[3] in ("up", "dn"):
        cur = store.hijri_adj(cid)
        store.set_hijri_adj(cid, max(-1, min(1, cur + (1 if parts[3] == "up" else -1))))
        text, markup = channel_fast_panel(cid)
        await bot.send_message(chat.id, "✅ تم تعديل التاريخ.\n" + text, reply_markup=markup)
        return
    if action == "op":                      # الرجوع يعدّل الرسالة نفسها فلا تتراكم
        text, markup = channel_panel(cid)
        await edit_panel(query, chat.id, text, markup)
        return
    if action == "ik":                      # اختيار ذكر محدد للقناة
        await bot.send_message(chat.id, "📖 اختر الذكر الذي يتكرر وحده في هذه القناة:",
                               reply_markup=channel_adhkar_markup(cid))
        return
    if action == "ika" and len(parts) > 3:
        try:
            index = int(parts[3])
        except ValueError:
            return
        if not (0 <= index < len(ADHKAR)):
            return
        await bot.send_message(chat.id, f"اخترت: «{short(ADHKAR[index])}»\n\n{CHOOSE_INTERVAL_PROMPT}",
                               reply_markup=channel_interval_markup(cid, index))
        return
    if action == "iki" and len(parts) > 4:
        try:
            index, minutes = int(parts[3]), int(parts[4])
        except ValueError:
            return
        if not (0 <= index < len(ADHKAR)) or minutes not in INTERVAL_CHOICES:
            return
        store.set_ikhtiyar(cid, index, minutes)
        schedule_for_chat(context.application, cid, replace=True)
        text, markup = channel_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action == "inc":                    # وقت مخصص للقناة: نطلب من المالك/المشرف كتابة عدد الدقائق في الخاص
        await ask_typed(chat, context, update.effective_user, "chinterval",
                        CHANNEL_INTERVAL_ASK_TEXT.format(title=channel_title(cid)), cid=cid,
                        panel_id=getattr(query.message, "message_id", None))
        return
    if action == "ikic" and len(parts) > 3:  # وقت مخصص للذكر المختار في القناة (مثل «مدة أخرى» في الخاص)
        try:
            index = int(parts[3])
        except ValueError:
            return
        if not (0 <= index < len(ADHKAR)):
            return
        await ask_typed(chat, context, update.effective_user, "chikinterval",
                        CHANNEL_INTERVAL_ASK_TEXT.format(title=channel_title(cid)), cid=cid, ik=index,
                        panel_id=getattr(query.message, "message_id", None))
        return
    if action == "sl":                      # وقت النوم للقناة
        text, markup = channel_sleep_panel(cid)
        await bot.send_message(chat.id, text, reply_markup=markup)
        return
    if action == "tz":                      # دولة القناة: نفس قائمة الدول المستعملة في المسار العادي
        await bot.send_message(
            chat.id,
            f"🌍 دولة القناة الآن: {channel_tz_text(cid)}\n"
            "اختر الدولة التي تُحسب بها أذكار الصباح والمساء وتذكير الصيام ووقت النوم، أو اكتب الفرق يدوياً:",
            reply_markup=country_keyboard(f"ch:zc:{cid}", f"ch:zm:{cid}"))
        return
    if action == "zc" and len(parts) > 3:
        try:
            index = int(parts[3])
        except ValueError:
            return
        if not (0 <= index < len(COUNTRIES)):
            return
        spec = make_zone_spec(index)
        if not zone_available(spec):
            await bot.send_message(chat.id, TZDATA_MISSING_TEXT.format(name=spec.get("label", "")),
                                   reply_markup=country_keyboard(f"ch:zc:{cid}", f"ch:zm:{cid}"))
            return
        store.set_tz(cid, spec)             # وقت النوم يتبع نفس الدولة تلقائياً
        store.clear_sleep_zone(cid)         # إلا إذا كان صاحبه اختار منطقة نوم صريحة سابقاً: تُلغى هنا
        schedule_daily(context.application, cid)
        schedule_fast(context.application, cid)
        text, markup = channel_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action in ("slp", "slx"):
        store.set_sleep(cid, action == "slp", store.get_sleep_tz(cid) or 3)
        text, markup = channel_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action == "slw" and len(parts) > 4:
        try:
            start_h, end_h = int(parts[3]), int(parts[4])
        except ValueError:
            return
        store.set_sleep_window(cid, (start_h, 0), (end_h, 0))
        store.set_sleep(cid, True, store.get_sleep_tz(cid) or 3)
        text, markup = channel_panel(cid)
        await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)
        return
    if action == "pz":
        store.set_paused(cid, not store.is_paused(cid))
    elif action == "in" and len(parts) > 3:
        minutes = parse_minutes(parts[3])       # نفس حدود «الوقت المخصص»: 1 إلى 100000 فقط
        if minutes is None:
            return                              # قيمة غير صالحة: لا تغيير
        store.set_interval(cid, minutes)
        schedule_for_chat(context.application, cid, replace=True)
        text, markup = channel_panel(cid)
        await edit_panel(query, chat.id, f"✅ تم ضبط المدة: {interval_phrase(minutes)}.\n{text}", markup)
        return
    elif action == "md" and len(parts) > 3:
        store.set_mode(cid, MODE_JUM3A if parts[3] == "j" else MODE_NORMAL)
        schedule_for_chat(context.application, cid, replace=True)
    elif action in ("ds", "dm"):
        kind = "s" if action == "ds" else "m"
        cfg = store.get_daily(cid, kind)
        store.set_daily(cid, kind, on=not cfg["on"],
                        time_str=cfg["time"] or DEFAULT_DAILY_TIMES.get(kind))
        schedule_daily(context.application, cid)
    elif action in ("ts", "tm"):
        kind = "s" if action == "ts" else "m"
        presets = ("04:00", "05:00", "06:00", "07:00", "08:00") if kind == "s" else (
            "16:00", "17:00", "18:00", "19:00", "20:00", "21:00")
        rows = [[InlineKeyboardButton(t, callback_data=f"ch:tv:{cid}:{kind}:{t}")] for t in presets]
        if kind == "m":
            rows.append([InlineKeyboardButton("🕌 بعد أذان العصر بساعة (تلقائي)", callback_data=f"ch:tva:{cid}")])
        rows.append([InlineKeyboardButton("وقت آخر 🕘", callback_data=f"ch:tsx:{cid}:{kind}")])
        rows.append([InlineKeyboardButton("↩️ رجوع إلى إعدادات القناة", callback_data=f"ch:op:{cid}")])
        await bot.send_message(chat.id, f"🕒 {DAILY_KINDS[kind][1]} الآن: {daily_time_line(cid, kind)}\nاختر الوقت:",
                               reply_markup=InlineKeyboardMarkup(rows))
        return
    elif action == "tsx" and len(parts) > 3 and parts[3] in DAILY_KINDS:
        kind = parts[3]
        await bot.send_message(chat.id, f"اختر ساعة {DAILY_KINDS[kind][1]}:",
                               reply_markup=channel_daily_hours_markup(cid, kind))
        return
    elif action == "tv" and len(parts) > 4:
        parsed = parse_time(parts[4] + (":" + parts[5] if len(parts) > 5 else ""))
        if parsed is None:
            return
        store.set_daily(cid, parts[3], time_str=format_time(*parsed))
        schedule_daily(context.application, cid)
    elif action == "fst":                  # وقت تذكير الصيام للقناة
        await bot.send_message(
            chat.id,
            f"🕒 تذكير الصيام الآن: {fast_state_text(cid)}\nاختر وقت وصول التذكير (مساء اليوم السابق للصيام):",
            reply_markup=channel_fast_time_markup(cid))
        return
    elif action == "fsx":
        kind = parts[3] if len(parts) > 3 and parts[3] in FAST_KINDS else None
        label = FAST_KINDS[kind][0] if kind else "الصيام"
        await bot.send_message(chat.id, f"اختر ساعة تذكير {label}:",
                               reply_markup=channel_fast_hours_markup(cid, kind))
        return
    elif action == "fsv" and len(parts) > 3:
        kind = parts[3] if parts[3] in FAST_KINDS else None
        rest = parts[4:] if kind else parts[3:]
        parsed = parse_time(rest[0] + (":" + rest[1] if len(rest) > 1 else "")) if rest else None
        if parsed is None:
            return
        tstr = format_time(*parsed)
        for k_ in ((kind,) if kind else tuple(FAST_KINDS)):
            store.set_fast(cid, k_, on=store.get_fast(cid, k_)["on"], time_str=tstr)
        schedule_fast(context.application, cid)
    text, markup = channel_panel(cid)
    await bot.send_message(chat.id, "✅ تم.\n" + text, reply_markup=markup)


def permission_problem(member, chat_info=None):
    """يحدد سبب المنع من حالة عضوية البوت: 'post' أو 'send' أو None."""
    status = getattr(member, "status", None)
    if status in (ChatMember.ADMINISTRATOR, ChatMember.OWNER):
        if getattr(member, "can_post_messages", None) is False:
            return "post"
        if getattr(member, "can_send_messages", None) is False:
            return "send"
        return None
    if status == ChatMember.RESTRICTED:
        return "send" if getattr(member, "can_send_messages", None) is False else None
    perms = getattr(chat_info, "permissions", None)
    if perms is not None and getattr(perms, "can_send_messages", True) is False:
        return "send"
    return None


ALERT_REPEAT_SECONDS = 5 * 3600     # لا يتكرر تنبيه الصلاحيات أكثر من مرة كل 5 ساعات
INTRO_REPEAT_SECONDS = 24 * 3600    # رسالة تعريف القناة تتكرر مرة كل 24 ساعة حتى تُوقف


def last_adder_for(cid):
    """معرّف من أضاف البوت إلى هذه المحادثة (من bot_additions.json)، أو None."""
    try:
        with open(ADDITIONS_FILE, "r", encoding="utf-8") as f:
            entries = json.load(f)
    except Exception:
        return None
    if not isinstance(entries, list):
        return None
    for entry in reversed(entries):
        try:
            if int(entry.get("chat_id")) == int(cid):
                return (entry.get("added_by") or {}).get("id")
        except (TypeError, ValueError):
            continue
    return None


def chat_type_of(cid):
    return (store.chats.get(store.key(cid)) or {}).get("type") or ""


def is_channel_chat(cid, reason=None):
    return reason == "post" or chat_type_of(cid) == "channel"


AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def ar_num(n):
    """الأرقام بالصيغة العربية الهندية (٧ بدل 7)."""
    return str(int(n)).translate(AR_DIGITS)


def human_since(seconds):
    """صيغة بشرية للمدة: «٧ أيام» أو «٣ ساعات» أو «٤٠ دقيقة»."""
    seconds = max(0, int(seconds))
    days = seconds // 86400
    if days >= 2:
        return f"{ar_num(days)} أيام"
    if days == 1:
        return "يوم واحد"
    hours = seconds // 3600
    if hours >= 2:
        return f"{ar_num(hours)} ساعات"
    if hours == 1:
        return "ساعة"
    minutes = max(1, seconds // 60)
    return f"{ar_num(minutes)} دقيقة"


def permission_alert_text(cid, reason, is_channel=None, first_seen=None):
    """نص التنبيه: مختلف بين القناة والمجموعة، ومختصر، ويذكر منذ متى المشكلة."""
    info = channels_registry().get(str(cid), {})
    title = info.get("title") or chat_label(cid)
    if is_channel is None:
        is_channel = is_channel_chat(cid, reason)
    if is_channel:
        why = ("أنا مشرف في القناة لكن بلا صلاحية «نشر الرسائل»." if reason == "post"
               else "أنا لست مشرفاً في القناة أو بلا صلاحية «نشر الرسائل».")
        fix = "إعدادات القناة ← المشرفون ← البوت ← تفعيل «نشر الرسائل»."
    else:
        why = "أنا عضو عادي في المجموعة أو لا أملك صلاحية الإرسال."
        fix = "ترقية البوت مشرفاً مع صلاحية إرسال الرسائل (والصور)."
    repeat = "كل ٥ ساعات" if not is_channel else "كل 5 ساعات"
    since = ""
    if first_seen:
        since = f"المشكلة قائمة منذ {human_since(time.time() - int(first_seen))}.\n"
    return (f"⚠️ لا أستطيع الإرسال في «{title}» ({cid}).\n{since}{why}\n"
            f"المطلوب: {fix}\n"
            f"سأذكّرك {repeat} حتى يُحلّ الأمر، أو أوقف التنبيه من الزر أدناه.")


def permission_steps_text(cid, reason, is_channel=None):
    """خطوات الحل المختصرة (زر «📋 الخطوات»)."""
    info = channels_registry().get(str(cid), {})
    title = info.get("title") or chat_label(cid)
    if is_channel is None:
        is_channel = is_channel_chat(cid, reason)
    if is_channel:
        return (f"خطوات الحل في القناة «{title}»:\n"
                "١) افتح القناة ← إدارة ← المشرفون.\n"
                "٢) اختر البوت.\n"
                "٣) فعّل «نشر الرسائل» ثم احفظ.")
    return (f"خطوات الحل في المجموعة «{title}»:\n"
            "١) افتح المجموعة ← إدارة ← المشرفون.\n"
            "٢) أضف البوت مشرفاً.\n"
            "٣) فعّل «إرسال الرسائل» و«إرسال الصور» ثم احفظ.")


def permission_alert_markup(cid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🔕 إيقاف هذا التنبيه", callback_data=f"perm:mute:{cid}"),
        InlineKeyboardButton("📋 الخطوات", callback_data=f"perm:help:{cid}"),
    ]])


def _alert_entry(alerts, cid):
    """توحيد شكل الحالة: {reason, last_sent, muted, target} مع دعم الشكل القديم (نص)."""
    raw = alerts.get(str(cid))
    if isinstance(raw, str):
        return {"reason": raw, "last_sent": 0, "muted": False, "target": None, "first_seen": 0}
    if isinstance(raw, dict):
        return {"reason": raw.get("reason"),
                "last_sent": int(raw.get("last_sent") or 0),
                "muted": bool(raw.get("muted")),
                "target": raw.get("target"),
                "first_seen": int(raw.get("first_seen") or 0)}
    return {"reason": None, "last_sent": 0, "muted": False, "target": None, "first_seen": 0}


async def notify_target_for_chat(bot, cid):
    """أول من يمكن مراسلته على الخاص: مالك القناة، ثم من أضاف البوت، ثم مالك المجموعة، ثم أول مشرف غير مخفي."""
    info = channels_registry().get(str(cid)) or {}
    creator = info.get("creator_id")
    if creator and has_private_chat(creator):
        return int(creator)
    adder = last_adder_for(cid)
    if adder and has_private_chat(adder):
        return int(adder)
    try:
        admins = await bot.get_chat_administrators(chat_id=cid)
    except TelegramError as exc:
        logger.warning("تعذر قراءة مشرفي %s للتنبيه: %s", cid, sanitize(exc))
        return None
    admins = admins or []
    ordered = [m for m in admins if getattr(m, "status", None) == ChatMember.OWNER] + \
              [m for m in admins if getattr(m, "status", None) != ChatMember.OWNER]
    for member in ordered:
        if getattr(member, "is_anonymous", False):
            continue
        user = getattr(member, "user", None)
        if user is not None and not getattr(user, "is_bot", False) and has_private_chat(user.id):
            return user.id
    return None


async def check_permission_and_alert(bot, cid):
    """بعد 5 أخطاء متتالية: يتحقق من الصلاحيات فعلياً، وينبّه المالك/من أضاف البوت
    مرة كل 5 ساعات على الأكثر، ويتوقف نهائياً إن ضغط «إيقاف هذا التنبيه»."""
    try:
        member = await bot.get_chat_member(chat_id=cid, user_id=bot.id)
    except TelegramError as exc:
        logger.warning("تعذر فحص صلاحيات البوت في %s: %s", cid, sanitize(exc))
        return None
    chat_info = None
    if getattr(member, "status", None) not in (ChatMember.ADMINISTRATOR, ChatMember.OWNER,
                                               ChatMember.RESTRICTED):
        try:
            chat_info = await bot.get_chat(chat_id=cid)
        except TelegramError:
            chat_info = None
    reason = permission_problem(member, chat_info)
    if not reason:
        return None
    alerts = _load_json_dict(PERM_ALERTS_FILE)
    entry = _alert_entry(alerts, cid)
    if entry["muted"]:
        return reason                        # أوقفه المستخدم نهائياً لهذه المحادثة
    now = int(time.time())
    if entry["reason"] == reason and now - entry["last_sent"] < ALERT_REPEAT_SECONDS:
        return reason                        # لم تمرّ 5 ساعات بعد
    target = await notify_target_for_chat(bot, cid)
    if target is None:
        return reason
    channel = is_channel_chat(cid, reason)
    first_seen = int(entry.get("first_seen") or now)   # يثبت عند أول رصد ولا يتغير بعدها
    try:
        await bot.send_message(chat_id=target,
                               text=permission_alert_text(cid, reason, channel, first_seen),
                               reply_markup=permission_alert_markup(cid))
    except TelegramError as exc:
        logger.warning("تعذر إرسال تنبيه الصلاحيات إلى %s: %s", target, sanitize(exc))
        return reason
    alerts[str(cid)] = {"reason": reason, "last_sent": now, "muted": False,
                        "target": target, "first_seen": first_seen}
    _save_json_dict(PERM_ALERTS_FILE, alerts)
    logger.info("أُرسل تنبيه صلاحيات لـ%s عن %s (%s)", target, cid, reason)
    return reason


async def perm_button(update: Update, context: ContextTypes.DEFAULT_TYPE, data):
    """أزرار تنبيه الصلاحيات: إيقاف نهائي، أو إعادة الخطوات. من الخاص، وللمرسَل إليه وحده."""
    query = update.callback_query
    user, chat = update.effective_user, update.effective_chat
    bot = context.bot
    if query is None or user is None or chat is None or chat.type != "private":
        await query.answer()
        return
    parts = (data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    cid = None
    if len(parts) > 2:
        try:
            cid = int(parts[2])
        except ValueError:
            cid = None
    if cid is None:
        await query.answer()
        return
    alerts = _load_json_dict(PERM_ALERTS_FILE)
    entry = _alert_entry(alerts, cid)
    if entry.get("target") and int(entry["target"]) != int(user.id):
        await query.answer("هذا التنبيه ليس لك.", show_alert=True)
        return
    await query.answer()
    if action == "mute":
        alerts[str(cid)] = {"reason": entry.get("reason"), "last_sent": entry.get("last_sent") or 0,
                            "muted": True, "target": user.id, "first_seen": entry.get("first_seen") or 0}
        _save_json_dict(PERM_ALERTS_FILE, alerts)
        await bot.send_message(chat.id, "🔕 تم. لن أرسل تنبيه الصلاحيات لهذه المحادثة بعد الآن.")
        return
    if action == "help":
        await bot.send_message(chat.id, permission_steps_text(cid, entry.get("reason") or "send"))
        return


def note_send_ok(cid):
    """نجاح الإرسال: تصفير العدّاد ومسح الحالة (مع الإبقاء على الإيقاف النهائي إن كان مفعّلاً)."""
    _fail_streak.pop(cid, None)
    alerts = _load_json_dict(PERM_ALERTS_FILE)
    if str(cid) not in alerts:
        return
    entry = _alert_entry(alerts, cid)
    if entry.get("muted"):
        alerts[str(cid)] = {"muted": True, "target": entry.get("target"),
                            "first_seen": entry.get("first_seen") or 0}
    else:
        alerts.pop(str(cid), None)
    try:
        _save_json_dict(PERM_ALERTS_FILE, alerts)
    except Exception:
        pass


async def note_send_failure(bot, cid):
    """فشل إرسال: بعد 5 أخطاء متتالية يفحص السبب فعلياً وينبّه إن كان نقص صلاحية."""
    n = _fail_streak.get(cid, 0) + 1
    _fail_streak[cid] = n
    if n >= FAIL_STREAK_LIMIT:
        await check_permission_and_alert(bot, cid)


async def handle_typed_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إن كان المستخدم في انتظار كتابة وقت: يتحقق منه ويحفظه. يعيد True إن تعامل مع الرسالة."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if chat is None or user is None or message is None or not message.text:
        return False
    if chat.type == "channel":      # لا كتابة قيم ولا تأكيدات داخل القناة
        return False
    pending = context.application.bot_data.get("await_time", {})
    state = pending.get((chat.id, user.id))
    if not state:
        return False
    if time.monotonic() > state["expires"]:
        pending.pop((chat.id, user.id), None)
        return False
    if chat.type != "private":
        reply = message.reply_to_message
        if reply is None or reply.message_id != state["prompt_id"]:
            return False
        if not await can_edit_settings(update, context):
            return False
    what = state.get("what", "time")
    pending_key = (chat.id, user.id)
    if what == "time":
        parsed = parse_time(message.text)
        if not parsed:
            await message.reply_text("الوقت غير صحيح. اكتبه بنظام 24 ساعة مثل 06:30 أو 18:15.")
            return True
        pending.pop(pending_key, None)
        await finish_daily_enable(chat, context, state["kind"], format_time(*parsed))
    elif what == "ftime":
        parsed = parse_time(message.text)
        if not parsed:
            await message.reply_text("الوقت غير صحيح. اكتبه بنظام 24 ساعة مثل 19:30.")
            return True
        pending.pop(pending_key, None)
        await finish_fast_enable(chat, context, state["kind"], format_time(*parsed))
    elif what == "interval":
        minutes = parse_minutes(message.text)
        if minutes is None:
            await message.reply_text(INTERVAL_BAD_TEXT)   # نفس نص الرفض في القناة والخاص
            return True
        pending.pop(pending_key, None)
        await apply_interval(chat, context, minutes, ik=state.get("ik"))
    elif what == "chinterval":
        minutes = parse_minutes(message.text)
        if minutes is None:
            await message.reply_text(INTERVAL_BAD_TEXT)   # الحالة تبقى: يعيد المحاولة
            return True
        cid = state.get("cid")
        allowed = isinstance(cid, int) and await can_manage_channel(context.bot, cid, user.id)
        if not allowed:
            pending.pop(pending_key, None)
            await message.reply_text("هذه القناة لم تعد تحت إدارتك، لم أغيّر شيئاً.")
            return True
        pending.pop(pending_key, None)
        info = channels_registry().get(str(cid)) or {}
        store.register(cid, info.get("title") or "", "channel")
        store.set_interval(cid, minutes)
        schedule_for_chat(context.application, cid, replace=True)
        await show_channel_panel(context.bot, chat.id, cid,
                                 f"✅ تم ضبط مدة التذكير في القناة: {interval_phrase(minutes)}.",
                                 panel_id=state.get("panel_id"))
    elif what == "chikinterval":
        minutes = parse_minutes(message.text)
        if minutes is None:
            await message.reply_text(INTERVAL_BAD_TEXT)
            return True
        cid, index = state.get("cid"), state.get("ik")
        if not isinstance(cid, int) or not isinstance(index, int) or not (0 <= index < len(ADHKAR)):
            pending.pop(pending_key, None)
            await message.reply_text("الذكر المختار لم يعد صالحاً في هذه القناة، لم أغيّر شيئاً. افتح إعدادات القناة واختر الذكر من جديد.")
            return True
        if not await can_manage_channel(context.bot, cid, user.id):
            pending.pop(pending_key, None)
            await message.reply_text("هذه القناة لم تعد تحت إدارتك، لم أغيّر شيئاً.")
            return True
        pending.pop(pending_key, None)
        info = channels_registry().get(str(cid)) or {}
        store.register(cid, info.get("title") or "", "channel")
        store.set_ikhtiyar(cid, index, minutes)
        schedule_for_chat(context.application, cid, replace=True)
        await show_channel_panel(context.bot, chat.id, cid, "✅ تم.", panel_id=state.get("panel_id"))
    elif what == "chwindow":                 # ساعات نوم مخصصة لقناة
        window = parse_window(message.text)
        if not window:
            await message.reply_text("لم أفهم الساعات. اكتب ساعتين مختلفتين، مثل: 22 6 أو 23:30 5:30.")
            return True
        cid = state.get("cid")
        if not isinstance(cid, int) or not await can_manage_channel(context.bot, cid, user.id):
            pending.pop(pending_key, None)
            await message.reply_text("هذه القناة لم تعد تحت إدارتك، لم أغيّر شيئاً.")
            return True
        pending.pop(pending_key, None)
        store.set_sleep_window(cid, *window)
        if store.get_sleep_tz(cid) is None:
            store.set_sleep_zone(cid, 3, sleep_tz_label(3))   # لا منطقة بعد: افتراضي مكة حتى يختار
        text, markup = channel_sleep_panel(cid)
        await context.bot.send_message(chat.id, f"✅ ساعات النوم: {sleep_window_text(cid)}.\n" + text, reply_markup=markup)
    elif what == "chgmt":                    # GMT يدوي لقناة (وقت النوم أو دولة القناة)
        minutes = parse_gmt(message.text)
        if minutes is None:
            await message.reply_text("الفرق غير صحيح. اكتبه مثل +3 أو -5 أو +5:30 (من -12 إلى +14).")
            return True
        cid = state.get("cid")
        if not isinstance(cid, int) or not await can_manage_channel(context.bot, cid, user.id):
            pending.pop(pending_key, None)
            await message.reply_text("هذه القناة لم تعد تحت إدارتك، لم أغيّر شيئاً.")
            return True
        pending.pop(pending_key, None)
        spec = {"gmt_minutes": minutes, "label": fmt_gmt_minutes(minutes)}
        if state.get("ctx") == "sleep":
            store.set_sleep_zone(cid, minutes / 60, spec["label"])
            text, markup = channel_sleep_panel(cid)
            await context.bot.send_message(chat.id, f"✅ وقت النوم على {spec['label']}.\n" + text, reply_markup=markup)
        else:
            store.set_tz(cid, spec)
            note = ""
            if store.get_daily(cid, "m")["asr"] and not capital_for_spec(spec):
                # «بعد أذان العصر» يحتاج عاصمة من القائمة؛ مع GMT يدوي نضع وقتاً صريحاً ونُعلن ذلك
                store.set_daily(cid, "m", asr=False, time_str=DEFAULT_DAILY_TIMES["m"])
                note = (f"⚠️ أذكار المساء كانت «بعد أذان العصر بساعة»، ولا يمكن حساب العصر بـGMT يدوي، "
                        f"فصارت {DEFAULT_DAILY_TIMES['m']}. غيّرها من «وقت المساء» إن أردت.\n")
            schedule_daily(context.application, cid)
            schedule_fast(context.application, cid)
            text, markup = channel_panel(cid)
            await context.bot.send_message(chat.id, note + f"✅ دولة القناة على {spec['label']}.\n" + text, reply_markup=markup)
    elif what == "window":
        window = parse_window(message.text)
        if not window:
            await message.reply_text("لم أفهم الساعات. اكتب ساعتين مختلفتين، مثل: 22 6 أو 23:30 5:30.")
            return True
        pending.pop(pending_key, None)
        store.register(chat.id, chat.title or "", chat.type)
        store.set_sleep_window(chat.id, *window)
        text = f"✅ ساعات النوم: {sleep_window_text(chat.id)}."
        if store.get_sleep_tz(chat.id) is None:
            text += "\nوقت النوم غير مفعّل بعد: فعّله من زر «وقت النوم» ليسري."
        await context.bot.send_message(chat.id, text)
    elif what == "gmt":
        minutes = parse_gmt(message.text)
        if minutes is None:
            await message.reply_text("الفرق غير صحيح. اكتبه مثل +3 أو -5 أو +5:30 (من -12 إلى +14).")
            return True
        pending.pop(pending_key, None)
        spec = {"gmt_minutes": minutes, "label": fmt_gmt_minutes(minutes)}
        if state.get("ctx") == "sleep":
            await enable_sleep(chat, context, spec)
        elif state.get("ctx") == "fast":
            kind = state.get("kind", "f")
            label = await apply_tz(chat, context, spec)
            if store.get_fast(chat.id, kind)["time"]:
                await context.bot.send_message(chat.id, f"✅ تم اختيار {label}.", reply_markup=fast_kind_keyboard(chat.id, kind))
            else:
                await context.bot.send_message(chat.id, "🕒 اختر وقت وصول التذكير:", reply_markup=fast_time_keyboard(kind))
        else:
            kind = state.get("kind", "s")
            label = await apply_tz(chat, context, spec)
            cfg = store.get_daily(chat.id, kind)
            if cfg["time"]:
                await context.bot.send_message(chat.id, f"✅ تم اختيار {label}.", reply_markup=daily_kind_keyboard(chat.id, kind))
            else:
                await context.bot.send_message(chat.id, "🕒 اختر وقت الإرسال:", reply_markup=daily_time_keyboard(kind, chat.id))
    else:
        pending.pop(pending_key, None)
        return False
    return True


async def on_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """رسالة عادية في الخاص: إن كانت وقتاً مطلوباً تُعالج، وإلا تسجيل المرسل ضمن «من تعامل مع البوت» (بدون رد)."""
    if is_owner(update):
        if await owner_reply_to_user(update, context):
            return
        if await handle_owner_text(update, context):
            return
    if await handle_typed_time(update, context):
        return
    chat = update.effective_chat
    user = update.effective_user
    if store.register(chat.id, user.full_name if user else "", chat.type):
        schedule_for_chat(context.application, chat.id)
    if not is_owner(update):
        # لا تُرسل رسالة المستخدم للمالك ولا تُحفظ إلا بعد ضغطه زر «راسل المالك»
        await collect_owner_message(update, context)


async def on_group_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """رد في مجموعة: يُعالج فقط إن كان وقتاً مطلوباً من مشرف، أو رسالة مشرف إلى المالك بعد زر «راسل المالك»."""
    if await handle_typed_time(update, context):
        return
    await collect_owner_message(update, context)


# ============================== بدء التشغيل ==============================

async def post_init(application: Application):
    """تسجيل الأوامر عند تلجرام، ثم استعادة جداول المحادثات المحفوظة من الملف.
    إعادة التشغيل لا ترسل رسائل: يستمر كل تذكير بعد مدته المعتادة، وتُعاد جدولة أذكار الصباح والمساء."""
    commands = [
        BotCommand("start", "شرح طريقة عمل البوت وبدء التذكير"),
        BotCommand("jum3a", "نمط الجمعة: الصلاة على النبي ﷺ بالمدة المختارة"),
        BotCommand("normal", "العودة إلى الأذكار المتنوعة بالمدة المختارة"),
        BotCommand("ikhtiyar", "اختيار ذكر محدد يتكرر وحده مع مدة تكراره"),
        BotCommand("sabah", "فتح أذكار الصباح"),
        BotCommand("masaa", "فتح أذكار المساء"),
        BotCommand("siyam", "تذكير صيام الاثنين والخميس والأيام البيض"),
    ]
    await application.bot.set_my_commands(commands)
    await application.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
    if OWNER_ID:
        try:   # أمر /owner يظهر في قائمة المالك وحده
            await application.bot.set_my_commands(commands + [BotCommand("owner", "لوحة المالك")], scope=BotCommandScopeChat(OWNER_ID))
        except TelegramError as exc:
            logger.warning("تعذّر تسجيل أمر المالك: %s", sanitize(exc))
    bad = [k for k in store.chats if not zone_available(store.get_tz_spec(k))]
    if bad:
        logger.warning("قاعدة المناطق الزمنية غير متاحة: %d محادثة بمنطقة مسماة لن تُجدول أذكارها الصباحية/المسائية، وتذكيراتها مع وقت النوم المفعّل ستُوقَف حتى يُثبَّت tzdata (pip install tzdata).", len(bad))
    logger.info("تم تسجيل الأوامر — ستظهر عند كتابة / في مربع الكتابة")
    try:   # تعريف مالكي القنوات المسجّلة مسبقاً، ثم مرة كل 24 ساعة حتى يُوقف
        await announce_pending_channels(application.bot)
        if application.job_queue is not None:
            application.job_queue.run_repeating(announce_channels_job, interval=3600, first=3600,
                                                name="channel_intro")
    except Exception as exc:
        logger.warning("تعذر تعريف القنوات المسجّلة: %s", exc)

    saved = store.all_chats()
    logger.info("استعادة %d محادثة محفوظة من التشغيل السابق", len(saved))
    skipped = 0
    for chat_id_str in saved:
        chat_id = as_chat_id(chat_id_str)
        if chat_id is None:          # مفتاح تالف في الملف لا يجوز أن يمنع تشغيل البوت
            skipped += 1
            logger.warning("مفتاح محادثة غير رقمي في السجل — تخطّيته: %r", str(chat_id_str)[:40])
            continue
        schedule_for_chat(application, chat_id)
        schedule_daily(application, chat_id)
        schedule_fast(application, chat_id)
    if skipped:
        logger.warning("تخطّي %d مفتاح محادثة تالف عند الإقلاع", skipped)

    # نسخة احتياطية عند كل تشغيل ثم كل ساعة (تُتجاهل إن لم تتغير البيانات)
    path = store.backup_now()
    if path:
        logger.info("نسخة احتياطية عند التشغيل: %s", path)
    if store.last_error:
        await notify_owner(application.bot, f"❌ فشل النسخ الاحتياطي عند التشغيل: {store.last_error}", key="backup-fail", gap=6 * 3600)
    if store.startup_note:
        await notify_owner(application.bot, "⚠️ " + store.startup_note)
    application.job_queue.run_repeating(
        backup_job, interval=BACKUP_EVERY_HOURS * 3600, first=BACKUP_EVERY_HOURS * 3600, name="auto-backup"
    )
    if os.environ.get("AZKAR_BACKUP_ENABLED", "false").strip().lower() in {"1", "true", "yes"}:
        application.job_queue.run_repeating(encrypted_state_backup_job, interval=24 * 3600, first=60, name="external-encrypted-backup")


def register_handlers(application):
    """ربط جميع المعالجات بالتطبيق."""
    # الأوامر
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("jum3a", cmd_jum3a))
    application.add_handler(CommandHandler("normal", cmd_normal))
    application.add_handler(CommandHandler("ikhtiyar", cmd_ikhtiyar))
    application.add_handler(CommandHandler("sabah", cmd_sabah))
    application.add_handler(CommandHandler("masaa", cmd_masaa))
    application.add_handler(CommandHandler("siyam", cmd_siyam))
    application.add_handler(CommandHandler("owner", cmd_owner, filters=filters.ChatType.PRIVATE))
    application.add_handler(CommandHandler("qana", cmd_channels, filters=filters.ChatType.PRIVATE))

    # كل أزرار القوائم (الوضعان، اختيار ذكر محدد، وقت النوم، الإيقاف المؤقت)
    application.add_handler(CallbackQueryHandler(on_button))

    # إضافة البوت إلى مجموعة (رسالة دخول أعضاء جدد)
    application.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_bot_added))

    # تغيّر حالة البوت نفسه: الإضافة/الطرده/الحظر — يغطي أيضاً حظر البوت في الخاص
    application.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    # إضافة البوت إلى قناة: تسجيلها ومراسلة مالكها (مجموعة معالجات منفصلة، لا تمسّ معالج المجموعات)
    application.add_handler(ChatMemberHandler(on_channel_added, ChatMemberHandler.MY_CHAT_MEMBER), group=1)

    # صور وتسجيلات وملفات المالك (غير المالك يمرّ إلى المعالج العادي)
    application.add_handler(MessageHandler(filters.ChatType.PRIVATE & (filters.PHOTO | filters.VOICE | filters.AUDIO | filters.VIDEO | filters.ANIMATION | filters.VIDEO_NOTE | filters.Sticker.ALL), on_owner_media))
    application.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.Document.ALL, on_owner_document))
    application.add_error_handler(on_error)

    # أي رسالة عادية في الخاص: تسجيل المرسل ضمن «من تعامل مع البوت»
    application.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, on_private_message))

    # رد مشرف في مجموعة على رسالة طلب الوقت
    application.add_handler(MessageHandler(
        filters.ChatType.GROUPS & filters.REPLY & ~filters.COMMAND, on_group_reply
    ))


def restore_test():
    """اختبار استعادة حقيقي دون تشغيل البوت ودون المساس بالملف الحي: ينسخ أحدث نسخة احتياطية إلى مجلد مؤقت،
    ثم يفتحها بنفس كلاس ChatStore الذي يستعمله البوت، ويقارنها بالبيانات الحالية."""
    import shutil
    live = ChatStore.__new__(ChatStore)
    live.path, live.backup_dir, live.keep = DATA_FILE, BACKUP_DIR, BACKUP_KEEP
    found = live.latest_valid_backup()
    if not found:
        print("❌ لا توجد نسخة احتياطية سليمة في", BACKUP_DIR)
        return 1
    path, chats = found
    tmp = tempfile.mkdtemp(prefix="azkar_restore_")
    try:
        copy = os.path.join(tmp, "chats_data.json")
        shutil.copyfile(path, copy)
        restored = ChatStore(copy, os.path.join(tmp, "none"))
        ok = restored.chats == chats and len(restored.chats) == len(chats)
        try:
            current = ChatStore._read_chats(DATA_FILE)
        except (OSError, ValueError):
            current = None
        print(("✅" if ok else "❌"), "الاستعادة من", os.path.basename(path), "→", len(restored.chats), "محادثة")
        if current is not None:
            print("   البيانات الحالية:", len(current), "محادثة")
            missing = [k for k in current if k not in restored.chats]
            print("   محادثات في الحالية وليست في النسخة:", len(missing))
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)



def start_health_server():
    """Expose an inexpensive liveness/readiness endpoint for Render's web service."""
    port = int(os.environ.get("PORT", "10000"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/healthz":
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok\n")

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, name="health-http", daemon=True).start()
    logger.info("health_server_started port=%s", port)


def create_encrypted_state_archive(output_path):
    """Pack the JSON bot state and encrypt directly to age, never writing plaintext archive."""
    import shutil
    import subprocess
    recipient = os.environ.get("BACKUP_AGE_RECIPIENT", "").strip()
    if not recipient.startswith("age1"):
        raise RuntimeError("encrypted backup recipient is missing")
    if not shutil.which("age"):
        raise RuntimeError("age command is unavailable")
    state_paths = [DATA_FILE, OWNER_FILE, CONTENT_FILE]
    existing = [p for p in state_paths if os.path.isfile(p)]
    if not existing:
        raise RuntimeError("no JSON state files available to back up")
    # The JSON state files are small. Stage a tar stream in memory, then age writes only ciphertext.
    import io, tarfile
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in existing:
            archive.add(path, arcname=os.path.basename(path), recursive=False)
    process = subprocess.Popen(
        ["age", "--encrypt", "--recipient", recipient, "--output", output_path],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        process.communicate(buffer.getvalue(), timeout=90)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        try: os.remove(output_path)
        except OSError: pass
        raise RuntimeError("age encryption timed out")
    if process.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        try: os.remove(output_path)
        except OSError: pass
        raise RuntimeError("age encryption failed")


async def encrypted_state_backup_job(context):
    """Daily encrypted state export, opt-in only; fail closed and alert owner on errors."""
    if os.environ.get("AZKAR_BACKUP_ENABLED", "false").strip().lower() not in {"1", "true", "yes"}:
        return
    token = os.environ.get("BOT_TOKEN", "").strip()
    recipient = os.environ.get("BACKUP_AGE_RECIPIENT", "").strip()
    if not token or not recipient.startswith("age1"):
        logger.error("encrypted_state_backup_skipped: required environment is missing")
        await notify_owner(context.bot, "⚠️ النسخ الاحتياطي المشفر متوقف: إعداد التشفير غير مكتمل.", key="external-backup-config", gap=86400)
        return
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(dir=DATA_DIR, prefix="azkar-backup-", suffix=".tar.gz.age")
        os.close(fd)
        create_encrypted_state_archive(temp_path)
        if os.path.getsize(temp_path) > 45 * 1024 * 1024:
            raise RuntimeError("encrypted archive exceeds 45 MiB safety cap")
        with open(temp_path, "rb") as encrypted_file:
            await context.bot.send_document(chat_id=OWNER_ID, document=encrypted_file, filename="azkar-state-backup.tar.gz.age", caption="نسخة احتياطية مشفّرة لبيانات بوت الأذكار")
        logger.info("encrypted_state_backup_sent bytes=%d", os.path.getsize(temp_path))
    except Exception as exc:
        logger.error("encrypted_state_backup_failed type=%s", type(exc).__name__)
        await notify_owner(context.bot, "⚠️ تعذّر إرسال النسخة الاحتياطية المشفّرة. لن تُرسل أي نسخة غير مشفّرة.", key="external-backup-fail", gap=86400)
    finally:
        if temp_path:
            try: os.remove(temp_path)
            except OSError: pass


def main():
    if "--restore-test" in sys.argv:
        sys.exit(restore_test())
    if "--backup-now" in sys.argv:
        path = store.backup_now()
        print("✅ نسخة جديدة:" if path else "ℹ️ لا حاجة لنسخة جديدة (لم تتغير البيانات أو السجل فارغ).", path or "")
        sys.exit(0)
    try:
        require_owner_id()
    except OwnerIdMissing as exc:
        print(f"⚠️  {exc}")
        sys.exit(1)

    if not BOT_TOKEN or ":" not in BOT_TOKEN:
        print("⚠️  توكن البوت غير مضبوط.")
        print("1) احصل على التوكن من @BotFather في تلجرام.")
        print("2) شغّل البوت بإحدى الطريقتين:")
        print('   • لينكس/ماك:         BOT_TOKEN="123456:ABC-DEF..." python azkar_bot.py')
        print('   • ويندوز PowerShell:  $env:BOT_TOKEN="123456:ABC-DEF..."; python azkar_bot.py')
        print('   أو افتح الملف وضع التوكن مباشرة في السطر: BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()')
        sys.exit(1)

    start_health_server()

    application = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    if application.job_queue is None:
        print('⚠️  مكتبة الجدولة غير مثبتة. ثبّت المتطلبات بالأمر: pip install -r requirements.txt')
        print('   أو: pip install "python-telegram-bot[job-queue]"')
        sys.exit(1)

    global APP
    APP = application
    register_handlers(application)

    logger.info("تشغيل البوت… (اضغط Ctrl+C للإيقاف)")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    main()
