#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت الأذكار — بوت تلجرام بالبايثون
====================================
الوظائف:
  • /start أو إضافة البوت لمجموعة: يرسل رسالة شرح واحدة ثم يذكّر كل 5 دقائق.
  • /jum3a: نمط الجمعة — رسالة الصلاة على النبي ﷺ كل 5 دقائق (حرفياً كما هي).
  • /normal: العودة للنمط العادي — ذكر عشوائي من الأذكار كل 5 دقائق (حرفياً كما هي).
  • الأوامر تُقترح تلقائياً فور كتابة "/" في مربع الكتابة.
  • عند توقف البوت وإعادة تشغيله: يرسل التذكير تلقائياً لكل المحادثات المحفوظة ويستمر كل 5 دقائق.

التشغيل:
  BOT_TOKEN="توكنك-هنا" python azkar_bot.py
  (التوكن من @BotFather — ملف chats_data.json يُنشأ تلقائياً بجانب هذا الملف لحفظ المحادثات)

المتطلبات: pip install -r requirements.txt
"""

import json
import logging
import os
import random
import sys
import tempfile

from telegram import BotCommand, BotCommandScopeAllGroupChats, ChatMember, Update
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ============================== الإعدادات ==============================

# ضع توكن البوت هنا بين علامتي التنصيص، أو مرّره عبر متغير البيئة BOT_TOKEN قبل التشغيل
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

INTERVAL_SECONDS = 5 * 60  # فترة التذكير: 5 دقائق

# ملف حفظ المحادثات (يُنشأ تلقائياً بجانب هذا الملف) — لا تحذفه حتى يكمل التذكير بعد إعادة التشغيل
DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chats_data.json")

MODE_NORMAL = "normal"  # النمط العادي: ذكر من الأذكار
MODE_JUM3A = "jum3a"    # نمط الجمعة: الصلاة على النبي ﷺ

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
# رسالة الشرح — الاستجابة التلقائية لـ /start ولإضافة البوت لمجموعة (رسالة واحدة تشرح كل شيء)
# ------------------------------------------------------------------
START_MESSAGE = (
    "السلام عليكم ورحمة الله وبركاته 🌿\n\n"
    "أنا بوت الأذكار، مهمتي أن أذكّركم بذكر الله.\n\n"
    "📌 كيف أعمل؟\n"
    "• أرسل لك ذكراً كل 5 دقائق تلقائياً.\n"
    "• أضفني إلى أي مجموعة وسأرسل التذكير فيها بنفس الطريقة.\n\n"
    "📌 أوامري (تظهر تلقائياً عند كتابة / في مربع الكتابة):\n"
    "• /jum3a — نمط الجمعة: رسالة الصلاة على النبي ﷺ كل 5 دقائق.\n"
    "• /normal — العودة للنمط العادي: ذكر من الأذكار كل 5 دقائق.\n\n"
    "📌 إذا توقفتُ لأي سبب ثم اشتغلت من جديد، سأرسل التذكير تلقائياً لمن تعامل معي وللمجموعات المسجّلة، ويستمر كل 5 دقائق.\n\n"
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

logger = logging.getLogger("azkar_bot")


# ============================== التخزين ==============================

class ChatStore:
    """يحفظ المحادثات المسجّلة ونمط كل محادثة في ملف JSON، ليستمر التذكير بعد إعادة تشغيل البوت."""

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
        k = self.key(chat_id)
        if k in self.chats:
            self.chats[k]["mode"] = mode
        else:
            self.chats[k] = {"mode": mode, "title": "", "type": "unknown"}
        self.save()

    def get_mode(self, chat_id):
        return self.chats.get(self.key(chat_id), {}).get("mode", MODE_NORMAL)

    def all_chats(self):
        return dict(self.chats)


store = ChatStore(DATA_FILE)


# ============================== المنطق ==============================

def mode_text(mode):
    """النص المرسل حسب نمط المحادثة: ذكر عشوائي أو رسالة الجمعة الحرفية."""
    if mode == MODE_JUM3A:
        return JUM3A_TEXT
    return random.choice(ADHKAR)


def ensure_scheduled(application, chat_id):
    """جدولة الإرسال كل 5 دقائق لهذه المحادثة إن لم تكن مجدولة مسبقاً."""
    name = str(chat_id)
    if application.job_queue.get_jobs_by_name(name):
        return
    application.job_queue.run_repeating(
        send_reminder,
        interval=INTERVAL_SECONDS,
        first=INTERVAL_SECONDS,
        chat_id=int(chat_id),
        name=name,
    )


def cancel_scheduled(application, chat_id):
    for job in application.job_queue.get_jobs_by_name(str(chat_id)):
        job.schedule_removal()


def forget_chat(context, chat_id):
    """حذف المحادثة من السجل وإلغاء مهمتها (عند الحظر أو الطرد أو اختفاء المحادثة)."""
    store.unregister(chat_id)
    cancel_scheduled(context.application, chat_id)


async def send_reminder(context: ContextTypes.DEFAULT_TYPE):
    """المهمة الدورية: ترسل الذكر المناسب لنمط المحادثة كل 5 دقائق."""
    chat_id = context.job.chat_id
    text = mode_text(store.get_mode(chat_id))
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


# ============================== المعالجات ==============================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """الاستجابة لـ /start: رسالة شرح واحدة + تسجيل المحادثة وبدء التذكير."""
    chat = update.effective_chat
    user = update.effective_user
    title = chat.title or (user.full_name if user else "")
    store.register(chat.id, title or "", chat.type)
    ensure_scheduled(context.application, chat.id)
    await update.effective_message.reply_text(START_MESSAGE)


async def cmd_jum3a(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تفعيل نمط الجمعة لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_JUM3A)
    ensure_scheduled(context.application, chat.id)
    await update.effective_message.reply_text(JUM3A_CONFIRM)


async def cmd_normal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """العودة إلى النمط العادي لهذه المحادثة فقط."""
    chat = update.effective_chat
    store.register(chat.id, chat.title or "", chat.type)
    store.set_mode(chat.id, MODE_NORMAL)
    ensure_scheduled(context.application, chat.id)
    await update.effective_message.reply_text(NORMAL_CONFIRM)


async def on_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إضافة البوت إلى مجموعة: رسالة شرح واحدة + بدء التذكير."""
    message = update.effective_message
    if not message or not message.new_chat_members:
        return
    bot_id = context.bot.id
    for member in message.new_chat_members:
        if member.id == bot_id:
            chat = update.effective_chat
            if store.register(chat.id, chat.title or "", chat.type):
                ensure_scheduled(context.application, chat.id)
                await message.reply_text(START_MESSAGE)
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
            ensure_scheduled(context.application, chat.id)
            try:
                await context.bot.send_message(chat.id, START_MESSAGE)
            except TelegramError:
                logger.warning("تعذر إرسال رسالة الشرح إلى %s", chat.id)
    elif new_status in gone and old_status in active:
        logger.info("أُزيل البوت أو حُظر في %s — سأوقف التذكير", chat.id)
        forget_chat(context, chat.id)


async def on_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أي رسالة عادية في الخاص: تسجيل المرسل ضمن «من تعامل مع البوت» (بدون رد)."""
    chat = update.effective_chat
    user = update.effective_user
    if store.register(chat.id, user.full_name if user else "", chat.type):
        ensure_scheduled(context.application, chat.id)


# ============================== بدء التشغيل ==============================

async def post_init(application: Application):
    """تسجيل الأوامر عند تلجرام حتى تُقترح تلقائياً فور كتابة "/" في مربع الكتابة،
    ثم بعد كل إعادة تشغيل: استعادة المحادثات المحفوظة وإرسال التذكير لها فوراً ثم الاستمرار كل 5 دقائق."""
    commands = [
        BotCommand("start", "شرح طريقة عمل البوت وبدء التذكير"),
        BotCommand("jum3a", "نمط الجمعة: الصلاة على النبي ﷺ كل 5 دقائق"),
        BotCommand("normal", "العودة إلى الأذكار المتنوعة كل 5 دقائق"),
    ]
    await application.bot.set_my_commands(commands)
    await application.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
    logger.info("تم تسجيل الأوامر — ستظهر عند كتابة / في مربع الكتابة")

    # استعادة المحادثات المحفوظة من chats_data.json، وجدولة التذكير لها،
    # وإرسال رسالة تذكير فورية لكل محادثة عند إعادة تشغيل البوت.
    saved = store.all_chats()
    logger.info("استعادة %d محادثة محفوظة من التشغيل السابق", len(saved))
    for chat_id_str, info in saved.items():
        chat_id = int(chat_id_str)
        ensure_scheduled(application, chat_id)
        try:
            await application.bot.send_message(
                chat_id=chat_id,
                text=mode_text(info.get("mode", MODE_NORMAL)),
            )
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
