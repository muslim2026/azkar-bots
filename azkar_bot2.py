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

import json
import logging
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone

from telegram import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    ChatMember,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.error import BadRequest, Forbidden, TelegramError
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
DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chats_data.json")

# صورة الترحيب المرفقة برسالة /start وأول استخدام (ضعها بجانب هذا الملف بنفس الاسم)
IMAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "azkar_start_image.png")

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
JUM3A_TEXT = "صل على النبي ﷺ.. صل على الرسول.. أكثر من الصلاة على النبي.. يا رجل صل على النبي .. صل على النبي ولا تنس سورة الكهف .  صل على النبي يا رجل .. ما بالك سهوا عن الصلاة على النبي .. صل على النبي يا أخي"

# ------------------------------------------------------------------
# رسالة الشرح — الاستجابة التلقائية لـ /start ولإضافة البوت لمجموعة، تُرسل مرفقة بصورة الترحيب
# ------------------------------------------------------------------
START_MESSAGE = (
    "السلام عليكم ورحمة الله وبركاته 🌿\n\n"
    "أنا بوت الأذكار، مهمتي أن أذكّركم بذكر الله.\n\n"
    "📌 كيف أعمل؟\n"
    "• أرسل لك ذكراً كل 5 دقائق تلقائياً.\n"
    "• أضفني إلى أي مجموعة وسأرسل التذكير فيها بنفس الطريقة.\n\n"
    "📌 أوامري (تظهر تلقائياً عند كتابة / في مربع الكتابة):\n"
    "• /jum3a — نمط الجمعة: رسالة الصلاة على النبي ﷺ كل 5 دقائق.\n"
    "• /normal — العودة للنمط العادي: ذكر من الأذكار كل 5 دقائق.\n"
    "• /ikhtiyar — اختيار ذكر محدد يتكرر وحده: كل 5 أو 10 أو 30 دقيقة.\n\n"
    "📌 اختر مباشرة من الأزرار بالأسفل: وضع الجمعة، الوضع العادي، اختيار ذكر محدد، وقت النوم 😴، أو الإيقاف المؤقت.\n\n"
    "📌 إذا توقفتُ لأي سبب ثم اشتغلت من جديد، سأرسل التذكير تلقائياً لمن تعامل معي وللمجموعات المسجّلة، ويستمر بنفس المدة المختارة.\n\n"
    "أكثروا من ذكر الله 🌿"
)

# رسائل تأكيد تغيير النمط
JUM3A_CONFIRM = (
    "✅ تم تفعيل نمط الجمعة.\n"
    "سأرسل رسالة الصلاة على النبي ﷺ كل 5 دقائق.\n"
    "للعودة إلى النمط العادي أرسل /normal"
)
NORMAL_CONFIRM = (
    "✅ عُدنا إلى النمط العادي.\n"
    "سأرسل ذكراً من الأذكار كل 5 دقائق.\n"
    "لتفعيل نمط الجمعة أرسل /jum3a"
)

# رسائل القوائم والتأكيدات
IKHTIYAR_PROMPT = "🎯 اختر الذكر الذي تريد أن يتكرر وحده:"
CHOOSE_INTERVAL_PROMPT = "⏱️ اختر المدة التي يتكرر بها هذا الذكر:"
IKHTIYAR_DONE = (
    "✅ تم التفعيل: «{dhikr}»\n"
    "سيتكرر هذا الذكر وحده {every}.\n"
    "للعودة إلى الأذكار المتنوعة أرسل /normal أو اختر «الوضع العادي» من القائمة."
)
SLEEP_MENU_PROMPT = (
    "😴 وقت النوم: يتوقف التذكير تلقائياً من 11 ليلاً إلى 6 صباحاً حسب التوقيت الذي تختاره.\n"
    "اختر تفعيله أو تعطيله:"
)
SLEEP_TZ_PROMPT = "🌍 اختر توقيتك من القائمة:"
SLEEP_ON_TEXT = (
    "✅ تم تفعيل وقت النوم ({label}).\n"
    "سيتوقف التذكير تلقائياً من 11 ليلاً إلى 6 صباحاً بتوقيتك، ثم يستأنف بعدها من تلقاء نفسه."
)
SLEEP_OFF_TEXT = "✅ تم تعطيل وقت النوم — سيعود التذكير إلى العمل في كل الأوقات."
PAUSED_TEXT = "⏸️ تم إيقاف التذكير مؤقتاً.\nلن يصلك أي ذكر حتى تضغط «استئناف التذكير» بالأسفل."
RESUMED_TEXT = "▶️ تم استئناف التذكير — سيكمل من جديد بنفس النمط والمدة."

# ------------------------------------------------------------------
# توقيتات وقت النوم — نصوص الأزرار حرفياً كما هي
# (نص زر GMT+3 أطول من حد نص الزر القديم في تلجرام (64 حرفاً) فقُسم زرّين متتاليين
#  بنفس callback_data، والنص الكامل حرفي تُجمع الجزأين عند الحاجة إليه)
# ------------------------------------------------------------------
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

    def __init__(self, path):
        self.path = path
        self.chats = {}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.chats = data.get("chats", {})
            if not isinstance(self.chats, dict):
                self.chats = {}
        except FileNotFoundError:
            self.chats = {}
        except (json.JSONDecodeError, OSError, ValueError):
            logger.warning("تعذّرت قراءة ملف البيانات %s — سأبدأ بسجل جديد", self.path)
            self.chats = {}

    def save(self):
        """حفظ آمن: كتابة في ملف مؤقت ثم استبدال الأصلي حتى لا يتلف السجل."""
        try:
            directory = os.path.dirname(self.path) or "."
            fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".chats_", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"chats": self.chats}, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
        except OSError:
            logger.exception("فشل حفظ ملف البيانات %s", self.path)

    @staticmethod
    def key(chat_id):
        return str(chat_id)

    def register(self, chat_id, title="", chat_type="private"):
        """يضيف المحادثة إن كانت جديدة. يعيد True إذا كانت إضافة جديدة."""
        k = self.key(chat_id)
        if k in self.chats:
            return False
        self.chats[k] = {"mode": MODE_NORMAL, "title": title, "type": chat_type}
        self.save()
        return True

    def unregister(self, chat_id):
        if self.chats.pop(self.key(chat_id), None) is not None:
            self.save()

    def set_mode(self, chat_id, mode):
        """تغيير النمط يعيد المدة إلى 5 دقائق ويمسح الذكر المحدد."""
        k = self.key(chat_id)
        if k in self.chats:
            info = self.chats[k]
            info["mode"] = mode
            info.pop("chosen", None)
            info["interval"] = 5
        else:
            self.chats[k] = {"mode": mode, "title": "", "type": "unknown", "interval": 5}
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

    def get_sleep_tz(self, chat_id):
        """يعيد فارق التوقيت (0..3) إذا كان وقت النوم مفعّلاً، وإلا None."""
        info = self.chats.get(self.key(chat_id), {})
        if not info.get("sleep_on"):
            return None
        tz = info.get("sleep_tz", 3)
        try:
            return int(tz)
        except (TypeError, ValueError):
            return 3

    def set_sleep(self, chat_id, enabled, tz=3):
        k = self.key(chat_id)
        if k in self.chats:
            info = self.chats[k]
            info["sleep_on"] = bool(enabled)
            info["sleep_tz"] = int(tz)
            self.save()

    def all_chats(self):
        return dict(self.chats)


store = ChatStore(DATA_FILE)


# ============================== المنطق ==============================

def reminder_text(chat_id):
    """النص المرسل حسب نمط المحادثة: ذكر عشوائي، رسالة الجمعة الحرفية، أو الذكر المحدد."""
    mode = store.get_mode(chat_id)
    if mode == MODE_JUM3A:
        return JUM3A_TEXT
    if mode == MODE_IKHTIYAR:
        index = store.chats.get(store.key(chat_id), {}).get("chosen")
        if isinstance(index, int) and 0 <= index < len(ADHKAR):
            return ADHKAR[index]
    return random.choice(ADHKAR)


def sleep_active(chat_id, now=None):
    """هل وقت النوم مفعّل وهل الآن ضمن (11 ليلاً - 6 صباحاً) بتوقيت المحادثة المختار؟"""
    tz = store.get_sleep_tz(chat_id)
    if tz is None:
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    local_hour = (now + timedelta(hours=tz)).hour
    return local_hour >= SLEEP_START_HOUR or local_hour < SLEEP_END_HOUR


def cancel_scheduled(application, chat_id):
    for job in application.job_queue.get_jobs_by_name(str(chat_id)):
        job.schedule_removal()


def schedule_for_chat(application, chat_id, replace=False):
    """جدولة التذكير لهذه المحادثة حسب النمط والمدة المحفوظة له (5 أو 10 أو 30 دقيقة)."""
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
    store.unregister(chat_id)
    cancel_scheduled(context.application, chat_id)


async def send_reminder(context: ContextTypes.DEFAULT_TYPE):
    """المهمة الدورية: ترسل الذكر المناسب لنمط المحادثة حسب مدتها، مع احترام الإيقاف المؤقت ووقت النوم."""
    chat_id = context.job.chat_id
    if store.is_paused(chat_id):
        return  # الإيقاف المؤقت: لا شيء يُرسل حتى الضغط على «استئناف التذكير»
    if sleep_active(chat_id):
        return  # وقت النوم: لا إرسال من 11 ليلاً إلى 6 صباحاً بتوقيت المحادثة
    text = reminder_text(chat_id)
    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except Forbidden:
        logger.info("البوت محظور أو مُزال من %s — سأوقف التذكير لهذه المحادثة", chat_id)
        forget_chat(context, chat_id)
    except BadRequest as exc:
        lowered = str(exc).lower()
        if "not found" in lowered or "upgraded" in lowered or "migrated" in lowered:
            logger.info("المحادثة %s لم تعد موجودة — سأوقف التذكير", chat_id)
            forget_chat(context, chat_id)
        else:
            logger.warning("تعذر الإرسال إلى %s: %s", chat_id, exc)
    except TelegramError:
        logger.exception("خطأ أثناء الإرسال إلى %s", chat_id)


# ============================== لوحات الأزرار ==============================

def short(text, limit=60):
    """تقصير نص زر الذكر حتى يبقى ضمن حد عرض الزر."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def interval_phrase(minutes):
    """صياغة عربية صحيحة للمدة: كل 5 دقائق، كل 10 دقائق، كل 30 دقيقة."""
    unit = "دقيقة" if 11 <= (minutes % 100) <= 99 else "دقائق"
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
        [InlineKeyboardButton("وقت النوم😴", callback_data="menu:sleep")],
        [InlineKeyboardButton(pause_label, callback_data="pz:toggle")],
    ])


def adhkar_keyboard():
    """قائمة الأذكار المتاحة في /ikhtiyar — كل ذكر زر."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(short(dhikr), callback_data=f"ik:a:{i}")]
        for i, dhikr in enumerate(ADHKAR)
    ])


def interval_keyboard(index):
    """اختيار مدة تكرار الذكر المحدد: 5 أو 10 أو 30 دقيقة."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(interval_phrase(m), callback_data=f"ik:i:{index}:{m}")]
        for m in INTERVAL_CHOICES
    ])


def sleep_menu_keyboard():
    """قائمة وقت النوم: تفعيل أو تعطيل."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("تفعيل ✅", callback_data="sl:pick")],
        [InlineKeyboardButton("تعطيل ❌", callback_data="sl:off")],
    ])


def sleep_tz_keyboard():
    """قائمة التوقيتات GMT بالنصوص الحرفية (زر GMT+3 مقسوم زرّين متتاليين بنفس callback_data)."""
    rows = []
    for entry in SLEEP_TIMEZONES:
        offset, labels = entry[0], entry[1:]
        rows.append([
            InlineKeyboardButton(label, callback_data=f"sl:tz:{offset}")
            for label in labels
        ])
    return InlineKeyboardMarkup(rows)


def sleep_tz_label(offset):
    """النص الكامل لتوقيت GMT كما هو حرفياً (يجمع أجزاء الزر المقسوم)."""
    for entry in SLEEP_TIMEZONES:
        if entry[0] == offset:
            return " ".join(entry[1:])
    return f"GMT+{offset}"


async def send_welcome(bot, chat_id):
    """رسالة الترحيب عند /start وأول استخدام: الصورة مرفقة بالنص + القائمة الرئيسية بالأزرار."""
    markup = main_menu_keyboard(chat_id)
    if os.path.exists(IMAGE_FILE):
        try:
            with open(IMAGE_FILE, "rb") as photo:
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=photo,
                    caption=START_MESSAGE if len(START_MESSAGE) <= 1024 else None,
                    reply_markup=markup,
                )
            if len(START_MESSAGE) > 1024:  # حد التلجرام للنص المرفق بالصورة — نرسل الشرح رسالة منفصلة
                await bot.send_message(chat_id=chat_id, text=START_MESSAGE, reply_markup=markup)
            return
        except TelegramError:
            logger.warning("تعذر إرسال صورة الترحيب إلى %s — سأرسل النص فقط", chat_id)
    await bot.send_message(chat_id=chat_id, text=START_MESSAGE, reply_markup=markup)


# ============================== المعالجات ==============================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """الاستجابة لـ /start: الصورة + رسالة الشرح + قائمة الأزرار + تسجيل المحادثة وبدء التذكير."""
    chat = update.effective_chat
    user = update.effective_user
    title = chat.title or (user.full_name if user else "")
    store.register(chat.id, title or "", chat.type)
    schedule_for_chat(context.application, chat.id)
    await send_welcome(context.bot, chat.id)


async def cmd_jum3a(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تفعيل نمط الجمعة لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_JUM3A)
    schedule_for_chat(context.application, chat.id, replace=True)
    await update.effective_message.reply_text(JUM3A_CONFIRM)


async def cmd_normal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """العودة إلى النمط العادي لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_NORMAL)
    schedule_for_chat(context.application, chat.id, replace=True)
    await update.effective_message.reply_text(NORMAL_CONFIRM)


async def cmd_ikhtiyar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ikhtiyar: قائمة الأذكار المتاحة بالأزرار — بعد الاختيار تظهر مدد التكرار."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    await update.effective_message.reply_text(IKHTIYAR_PROMPT, reply_markup=adhkar_keyboard())


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """كل أزرار القوائم: توجيه حسب callback_data وتنفيذ الاختيار على المحادثة الحالية."""
    query = update.callback_query
    chat = update.effective_chat
    if query is None or chat is None:
        return
    await query.answer()
    data = query.data or ""
    bot = context.bot

    if data in ("menu:jum3a", "menu:normal"):
        mode = MODE_JUM3A if data == "menu:jum3a" else MODE_NORMAL
        store.register(chat.id, chat.title or "", chat.type)
        store.set_mode(chat.id, mode)
        schedule_for_chat(context.application, chat.id, replace=True)
        await bot.send_message(chat.id, JUM3A_CONFIRM if mode == MODE_JUM3A else NORMAL_CONFIRM)

    elif data == "menu:ik":
        store.register(chat.id, chat.title or "", chat.type)
        await bot.send_message(chat.id, IKHTIYAR_PROMPT, reply_markup=adhkar_keyboard())

    elif data == "menu:sleep":
        tz = store.get_sleep_tz(chat.id)
        text = SLEEP_MENU_PROMPT if tz is None else (
            f"😴 وقت النوم مفعّل حالياً: {sleep_tz_label(tz)}\n\n{SLEEP_MENU_PROMPT}"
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
        await bot.send_message(chat.id, SLEEP_ON_TEXT.format(label=sleep_tz_label(offset)))

    elif data == "sl:off":
        store.register(chat.id, chat.title or "", chat.type)
        store.set_sleep(chat.id, False)
        await bot.send_message(chat.id, SLEEP_OFF_TEXT)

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


async def on_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إضافة البوت إلى مجموعة: الصورة + رسالة الشرح + قائمة الأزرار + بدء التذكير."""
    message = update.effective_message
    if not message or not message.new_chat_members:
        return
    bot_id = context.bot.id
    for member in message.new_chat_members:
        if member.id == bot_id:
            chat = update.effective_chat
            if store.register(chat.id, chat.title or "", chat.type):
                schedule_for_chat(context.application, chat.id)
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
        if store.register(chat.id, chat.title or "", chat.type):
            schedule_for_chat(context.application, chat.id)
            await send_welcome(context.bot, chat.id)
    elif new_status in gone and old_status in active:
        logger.info("أُزيل البوت أو حُظر في %s — سأوقف التذكير", chat.id)
        forget_chat(context, chat.id)


async def on_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أي رسالة عادية في الخاص: تسجيل المرسل ضمن «من تعامل مع البوت» (بدون رد)."""
    chat = update.effective_chat
    user = update.effective_user
    if store.register(chat.id, user.full_name if user else "", chat.type):
        schedule_for_chat(context.application, chat.id)


# ============================== بدء التشغيل ==============================

async def post_init(application: Application):
    """تسجيل الأوامر عند تلجرام حتى تُقترح تلقائياً فور كتابة "/" في مربع الكتابة،
    ثم بعد كل إعادة تشغيل: استعادة المحادثات المحفوظة بجداولها وإعداداتها وإرسال تذكير فوري للمحادثات النشطة."""
    commands = [
        BotCommand("start", "شرح طريقة عمل البوت وبدء التذكير"),
        BotCommand("jum3a", "نمط الجمعة: الصلاة على النبي ﷺ كل 5 دقائق"),
        BotCommand("normal", "العودة إلى الأذكار المتنوعة كل 5 دقائق"),
        BotCommand("ikhtiyar", "اختيار ذكر محدد يتكرر وحده مع مدة تكراره"),
    ]
    await application.bot.set_my_commands(commands)
    await application.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
    logger.info("تم تسجيل الأوامر — ستظهر عند كتابة / في مربع الكتابة")

    # استعادة المحادثات المحفوظة من chats_data.json: جدولة كل محادثة حسب مدتها،
    # وإرسال تذكير فوري لكل محادثة غير موقوفة وغير موجودة في وقت النوم.
    saved = store.all_chats()
    logger.info("استعادة %d محادثة محفوظة من التشغيل السابق", len(saved))
    for chat_id_str, info in saved.items():
        chat_id = int(chat_id_str)
        schedule_for_chat(application, chat_id)
        if info.get("paused") or sleep_active(chat_id):
            continue
        try:
            await application.bot.send_message(chat_id=chat_id, text=reminder_text(chat_id))
        except Forbidden:
            logger.info("البوت محظور في %s — سأحذفها من السجل", chat_id)
            store.unregister(chat_id_str)
        except (BadRequest, TelegramError) as exc:
            logger.warning("تعذر إرسال التذكير الاستعادي إلى %s: %s", chat_id, exc)


def register_handlers(application):
    """ربط جميع المعالجات بالتطبيق."""
    # الأوامر
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("jum3a", cmd_jum3a))
    application.add_handler(CommandHandler("normal", cmd_normal))
    application.add_handler(CommandHandler("ikhtiyar", cmd_ikhtiyar))

    # كل أزرار القوائم (الوضعان، اختيار ذكر محدد، وقت النوم، الإيقاف المؤقت)
    application.add_handler(CallbackQueryHandler(on_button))

    # إضافة البوت إلى مجموعة (رسالة دخول أعضاء جدد)
    application.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_bot_added))

    # تغيّر حالة البوت نفسه: الإضافة/الطرده/الحظر — يغطي أيضاً حظر البوت في الخاص
    application.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    # أي رسالة عادية في الخاص: تسجيل المرسل ضمن «من تعامل مع البوت»
    application.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, on_private_message))


def main():
    if not BOT_TOKEN or ":" not in BOT_TOKEN:
        print("⚠️  توكن البوت غير مضبوط.")
        print("1) احصل على التوكن من @BotFather في تلجرام.")
        print("2) شغّل البوت بإحدى الطريقتين:")
        print('   • لينكس/ماك:         BOT_TOKEN="123456:ABC-DEF..." python azkar_bot.py')
        print('   • ويندوز PowerShell:  $env:BOT_TOKEN="123456:ABC-DEF..."; python azkar_bot.py')
        print('   أو افتح الملف وضع التوكن مباشرة في السطر: BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()')
        sys.exit(1)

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
