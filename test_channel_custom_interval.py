"""اختبارات إعدادات القناة في بوت الأذكار (وقت مخصص + تكافؤ مع إعدادات الخاص).

تشغيلها من جذر المستودع:
    python -m unittest test_channel_custom_interval -v

لا تحتاج شبكة ولا توكن: كل نداءات تيليجرام مستبدلة بكائنات وهمية، وملف البيانات
يُكتب في مجلد مؤقت (AZKAR_DATA_DIR) حتى لا يُلمس /data الحقيقي.
"""
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

_TMP = tempfile.mkdtemp(prefix="azkar-tests-")
os.environ["AZKAR_DATA_DIR"] = _TMP          # قبل الاستيراد: كل الكتابة في مجلد مؤقت
os.environ.setdefault("BOT_TOKEN", "")

import azkar_bot11 as bot  # noqa: E402

PRIVATE_CHAT = 1000000001         # محادثة خاص وهمية للاختبار
USER_ID = 1000000002              # معرّف مستخدم وهمي للاختبار
CHANNEL_A = -1001111222333        # قناة وهمية للاختبار
CHANNEL_B = -1004445556667
CHANNEL_C = -1009998887776
ALL_CHANNELS = (CHANNEL_A, CHANNEL_B, CHANNEL_C)


# ------------------------------ كائنات وهمية ------------------------------

class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.caption = None
        self.photo = None
        self.reply_to_message = None
        self.message_id = 1
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class FakeJobQueue:
    def __init__(self):
        self.repeats = []

    def get_jobs_by_name(self, name):
        return []

    def run_repeating(self, fn, interval, first, chat_id, name):
        self.repeats.append({"interval": interval, "first": first, "chat_id": chat_id, "name": name})

    def run_daily(self, fn, time, days=None, chat_id=None, name=None, **kwargs):
        self.repeats.append({"interval": None, "first": None, "chat_id": chat_id, "name": name, "daily": time})


class FakeBot:
    def __init__(self):
        self.sent = []
        self.photos = []
        self.edits = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append({"chat_id": chat_id, "text": text, "markup": kwargs.get("reply_markup")})
        return SimpleNamespace(message_id=1000 + len(self.sent))

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self.photos.append({"chat_id": chat_id, "photo": photo, "caption": caption})
        return SimpleNamespace(message_id=2000 + len(self.photos))

    async def edit_message_text(self, chat_id=None, message_id=None, text="", **kwargs):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text,
                           "markup": kwargs.get("reply_markup")})


class FakeApplication:
    def __init__(self):
        self.job_queue = FakeJobQueue()
        self.bot_data = {}


class FakeContext:
    def __init__(self):
        self.bot = FakeBot()
        self.application = FakeApplication()


class FakeQuery:
    def __init__(self):
        self.answered = 0
        self.edits = []
        self.message = SimpleNamespace(chat=SimpleNamespace(id=PRIVATE_CHAT), message_id=1)
        self.bot = None

    async def answer(self, *args, **kwargs):
        self.answered += 1

    async def edit_message_text(self, text, **kwargs):
        self.edits.append({"text": text, "markup": kwargs.get("reply_markup")})


def make_update(text, chat_type="private", chat_id=PRIVATE_CHAT, user_id=USER_ID):
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type, title=""),
        effective_user=SimpleNamespace(id=user_id, full_name="مالك القناة"),
        effective_message=FakeMessage(text),
    )


def pending_state(context, what="chinterval", minutes_left=600, **extra):
    state = {"what": what, "expires": time.monotonic() + minutes_left, "prompt_id": 1, **extra}
    context.application.bot_data.setdefault("await_time", {})[(PRIVATE_CHAT, USER_ID)] = state
    return state


def callbacks(markup):
    return [btn.callback_data for row in markup.inline_keyboard for btn in row]


def labels(markup):
    return [btn.text for row in markup.inline_keyboard for btn in row]


def callbacks_of(markup, prefix):
    return [cb for cb in callbacks(markup) if cb and cb.startswith(prefix)]


class StoreIsolationMixin:
    """يمسح مفاتيح الاختبار من السجل حتى لا تتأثر اختبارات بعضها."""

    def tearDown(self):
        for cid in ALL_CHANNELS:
            bot.store.chats.pop(bot.store.key(cid), None)
        bot.store.save()


async def press(context, data, can_manage=True, user_id=USER_ID):
    """يضغط زراً في إعدادات القناة كما يفعل المالك/المشرف من الخاص."""
    query = FakeQuery()
    update = SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private", title=""),
        effective_user=SimpleNamespace(id=user_id, full_name="مالك القناة"),
        effective_message=FakeMessage(""),
    )
    with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=can_manage)):
        await bot.channel_button(update, context, data)
    return query


# ------------------------------ 1) التحقق من الرقم ------------------------------

class ParseMinutesTest(StoreIsolationMixin, unittest.TestCase):
    def test_accepts_one_and_upper_bound(self):
        self.assertEqual(bot.parse_minutes("1"), 1)
        self.assertEqual(bot.parse_minutes("100000"), 100000)

    def test_accepts_ordinary_values_and_spaces(self):
        self.assertEqual(bot.parse_minutes("45"), 45)
        self.assertEqual(bot.parse_minutes("  7  "), 7)
        self.assertEqual(bot.parse_minutes("٠٠٤٥"), 45)   # أرقام عربية

    def test_rejects_zero_and_above_upper_bound(self):
        self.assertIsNone(bot.parse_minutes("0"))
        self.assertIsNone(bot.parse_minutes("100001"))
        self.assertIsNone(bot.parse_minutes("999999"))

    def test_rejects_empty_and_letters_and_symbols(self):
        self.assertIsNone(bot.parse_minutes(""))
        self.assertIsNone(bot.parse_minutes("   "))
        self.assertIsNone(bot.parse_minutes("abc"))
        self.assertIsNone(bot.parse_minutes("45 دقيقة"))
        self.assertIsNone(bot.parse_minutes("-5"))
        self.assertIsNone(bot.parse_minutes("5.5"))
        self.assertIsNone(bot.parse_minutes(None))

    def test_bounds_are_the_documented_ones(self):
        self.assertEqual(bot.MAX_INTERVAL_MINUTES, 100000)


# ------------------------------ 2) الحفظ والافتراضي ------------------------------

class StoreTest(StoreIsolationMixin, unittest.TestCase):
    def test_default_interval_is_five_minutes(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    def test_set_and_get_custom_values(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        for value in (1, 2, 45, 1440, 100000):
            bot.store.set_interval(CHANNEL_A, value)
            self.assertEqual(bot.store.get_interval(CHANNEL_A), value)

    def test_value_survives_restart(self):
        """إعادة التشغيل = نسخة جديدة من ChatStore تقرأ نفس الملف من القرص."""
        bot.store.register(CHANNEL_B, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_B, 100000)
        restarted = bot.ChatStore(bot.DATA_FILE, bot.BACKUP_DIR)
        self.assertEqual(restarted.get_interval(CHANNEL_B), 100000)

    def test_value_is_written_to_the_data_file(self):
        bot.store.register(CHANNEL_B, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_B, 4321)
        with open(bot.DATA_FILE, encoding="utf-8") as handle:
            raw = handle.read()
        self.assertIn('"interval": 4321', raw)


# ------------------------------ 3) لوحة القناة: زر واحد للمدة ------------------------------

class ChannelPanelTest(StoreIsolationMixin, unittest.TestCase):
    def test_panel_has_a_single_interval_button_first(self):
        _, markup = bot.channel_panel(CHANNEL_A)
        first_row = markup.inline_keyboard[0]
        self.assertEqual(len(first_row), 1)
        self.assertEqual(first_row[0].text, "⏱️ متى يتكرر الذكر")
        self.assertEqual(first_row[0].callback_data, f"ch:ip:{CHANNEL_A}")

    def test_panel_no_longer_shows_the_presets_directly(self):
        _, markup = bot.channel_panel(CHANNEL_A)
        self.assertEqual(callbacks_of(markup, f"ch:in:{CHANNEL_A}"), [])
        self.assertEqual(callbacks_of(markup, f"ch:inc:{CHANNEL_A}"), [])

    def test_panel_shows_the_custom_value_in_words(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 2)
        text, _ = bot.channel_panel(CHANNEL_A)
        self.assertIn("• المدة: كل دقيقتين", text)
        bot.store.set_interval(CHANNEL_A, 100000)
        text, _ = bot.channel_panel(CHANNEL_A)
        self.assertIn("• المدة: كل 100000 دقيقة", text)

    def test_interval_panel_has_presets_and_custom(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        text, markup = bot.channel_interval_panel(CHANNEL_A)
        for minutes in (1, 5, 10, 30, 60):
            self.assertIn(f"ch:in:{CHANNEL_A}:{minutes}", callbacks(markup))
        self.assertIn(f"ch:inc:{CHANNEL_A}", callbacks(markup))
        self.assertIn(f"ch:op:{CHANNEL_A}", callbacks(markup))   # رجوع إلى اللوحة
        self.assertIn("1 إلى 100000", text)

    def test_callback_data_fits_telegram_limit(self):
        for payload in (f"ch:in:{CHANNEL_A}:100000", f"ch:ikic:{CHANNEL_A}:{len(bot.ADHKAR) - 1}",
                        f"ch:fsm:{CHANNEL_A}:w", f"ch:dop:{CHANNEL_A}:s"):
            self.assertLessEqual(len(payload.encode("utf-8")), 64, payload)


# ------------------------------ 4) زر «متى يتكرر الذكر» ------------------------------

class IntervalButtonTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_press_opens_the_interval_buttons_in_the_same_message(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        query = await press(context, f"ch:ip:{CHANNEL_A}")
        self.assertEqual(context.bot.sent, [])          # لا رسالة جديدة
        self.assertEqual(len(query.edits), 1)           # الرسالة نفسها تغيّرت
        self.assertIn(f"ch:inc:{CHANNEL_A}", callbacks(query.edits[0]["markup"]))

    async def test_preset_from_the_new_panel_is_saved_and_scheduled(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        for minutes in (1, 5, 10, 30, 60):
            query = await press(context, f"ch:in:{CHANNEL_A}:{minutes}")
            self.assertEqual(bot.store.get_interval(CHANNEL_A), minutes)
            self.assertEqual(context.application.job_queue.repeats[-1]["chat_id"], CHANNEL_A)
            self.assertEqual(context.application.job_queue.repeats[-1]["interval"], minutes * 60)
            self.assertEqual(len(query.edits), 1)       # اللوحة عادت في الرسالة نفسها
            self.assertIn("✅ تم ضبط المدة", query.edits[0]["text"])
            self.assertIn(f"ch:ip:{CHANNEL_A}", callbacks(query.edits[0]["markup"]))

    async def test_preset_replaces_a_custom_value(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 4321)
        await press(FakeContext(), f"ch:in:{CHANNEL_A}:10")
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 10)

    async def test_out_of_range_preset_changes_nothing(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 7)
        for bad in ("100001", "0", "abc"):
            await press(FakeContext(), f"ch:in:{CHANNEL_A}:{bad}")
            self.assertEqual(bot.store.get_interval(CHANNEL_A), 7, bad)

    async def test_person_without_channel_rights_cannot_change_anything(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 30)
        context = FakeContext()
        query = await press(context, f"ch:in:{CHANNEL_A}:10", can_manage=False)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 30)
        self.assertEqual(query.edits, [])


# ------------------------------ 5) الكتابة الحرة (وقت مخصص) ------------------------------

class TypedChannelIntervalTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def run_typed(self, text, can_manage=True, state_kwargs=None):
        context = FakeContext()
        pending_state(context, **(state_kwargs or {}))
        update = make_update(text)
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=can_manage)):
            handled = await bot.handle_typed_time(update, context)
        return handled, update, context

    async def test_valid_value_is_saved_and_scheduled(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, update, context = await self.run_typed("45", state_kwargs={"cid": CHANNEL_A})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 45)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 45 * 60)
        self.assertNotIn((PRIVATE_CHAT, USER_ID), context.application.bot_data["await_time"])
        self.assertIn("✅ تم ضبط مدة التذكير في القناة", context.bot.sent[-1]["text"])

    async def test_bounds_are_accepted(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        for value in ("1", "100000"):
            handled, _, context = await self.run_typed(value, state_kwargs={"cid": CHANNEL_A})
            self.assertTrue(handled)
            self.assertEqual(bot.store.get_interval(CHANNEL_A), int(value))
            self.assertEqual(context.application.job_queue.repeats[-1]["interval"], int(value) * 60)

    async def test_rejects_out_of_range_and_keeps_previous_value(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 30)
        for bad in ("0", "100001", "999999", "-3", "5.5", "   ", "abc", "45 دقيقة"):
            handled, update, context = await self.run_typed(bad, state_kwargs={"cid": CHANNEL_A})
            self.assertTrue(handled, bad)
            self.assertEqual(bot.store.get_interval(CHANNEL_A), 30, bad)
            self.assertEqual(update.effective_message.replies[-1], bot.INTERVAL_BAD_TEXT, bad)
            self.assertEqual(context.bot.sent, [])
            self.assertIn((PRIVATE_CHAT, USER_ID), context.application.bot_data["await_time"])

    async def test_empty_message_is_not_treated_as_an_answer(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, _, _ = await self.run_typed("", state_kwargs={"cid": CHANNEL_A})
        self.assertFalse(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    async def test_expired_prompt_is_ignored(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, _, _ = await self.run_typed("7", state_kwargs={"cid": CHANNEL_A, "minutes_left": -1})
        self.assertFalse(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    async def test_person_without_rights_changes_nothing(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 30)
        handled, update, _ = await self.run_typed("7", can_manage=False, state_kwargs={"cid": CHANNEL_A})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 30)
        self.assertIn("لم تعد تحت إدارتك", update.effective_message.replies[-1])

    async def test_value_for_a_chosen_dhikr(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        handled, _, context = await self.run_typed("60", state_kwargs={"what": "chikinterval", "cid": CHANNEL_C, "ik": 3})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_C), 60)
        self.assertEqual(bot.store.get_mode(CHANNEL_C), bot.MODE_IKHTIYAR)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 3600)

    async def test_dhikr_index_problem_has_its_own_message(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        handled, update, _ = await self.run_typed(
            "60", state_kwargs={"what": "chikinterval", "cid": CHANNEL_C, "ik": len(bot.ADHKAR) + 3})
        self.assertTrue(handled)
        reply = update.effective_message.replies[-1]
        self.assertIn("الذكر المختار", reply)
        self.assertNotIn("لم تعد تحت إدارتك", reply)

    async def test_prompt_names_the_channel(self):
        context = FakeContext()
        update = SimpleNamespace(
            callback_query=FakeQuery(),
            effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private", title=""),
            effective_user=SimpleNamespace(id=USER_ID, full_name="مالك القناة"),
            effective_message=FakeMessage(""),
        )
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)), \
                patch.object(bot, "channel_title", return_value="قناة الاختبار"):
            await bot.channel_button(update, context, f"ch:inc:{CHANNEL_A}")
        text = context.bot.sent[-1]["text"]
        self.assertIn("قناة الاختبار", text)
        self.assertIn("1 إلى 100000", text)

    async def test_rejection_text_is_used_verbatim_by_both_paths(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chinterval", cid=CHANNEL_A)
        update = make_update("100001")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        context2 = FakeContext()
        pending_state(context2, what="interval")
        update2 = make_update("100001")
        await bot.handle_typed_time(update2, context2)
        self.assertEqual(update.effective_message.replies[-1], bot.INTERVAL_BAD_TEXT)
        self.assertEqual(update2.effective_message.replies[-1], bot.INTERVAL_BAD_TEXT)


# ------------------------------ 6) وقت النوم: دولة ونافذة مخصصة ------------------------------

class ChannelSleepTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_sleep_panel_offers_country_manual_and_custom_window(self):
        _, markup = bot.channel_sleep_panel(CHANNEL_A)
        self.assertIn(f"ch:slz:{CHANNEL_A}", callbacks(markup))
        self.assertIn(f"ch:slm:{CHANNEL_A}", callbacks(markup))
        self.assertIn(f"ch:slc:{CHANNEL_A}", callbacks(markup))

    async def test_custom_window_is_saved_and_enables_sleep(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chwindow", cid=CHANNEL_A)
        update = make_update("22 6")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            handled = await bot.handle_typed_time(update, context)
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_sleep_window(CHANNEL_A), ((22, 0), (6, 0)))
        self.assertIsNotNone(bot.store.get_sleep_tz(CHANNEL_A))

    async def test_custom_window_rejects_nonsense(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chwindow", cid=CHANNEL_A)
        update = make_update("abc")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertIsNone(bot.store.get_sleep_tz(CHANNEL_A))
        self.assertIn("لم أفهم الساعات", update.effective_message.replies[-1])

    async def test_country_choice_sets_the_sleep_zone(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        await press(FakeContext(), f"ch:slzc:{CHANNEL_A}:0")
        self.assertIsNotNone(bot.store.get_sleep_tz(CHANNEL_A))

    async def test_manual_gmt_sets_the_sleep_label(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A, ctx="sleep")
        update = make_update("+3")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertIn("+3", bot.store.get_sleep_label(CHANNEL_A))

    async def test_custom_window_needs_channel_rights(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chwindow", cid=CHANNEL_A)
        update = make_update("22 6")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=False)):
            await bot.handle_typed_time(update, context)
        self.assertIsNone(bot.store.get_sleep_tz(CHANNEL_A))
        self.assertIn("لم تعد تحت إدارتك", update.effective_message.replies[-1])


# ------------------------------ 7) أذكار الصباح والمساء ------------------------------

class ChannelDailyTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_panel_has_open_now_and_media_buttons(self):
        _, markup = bot.channel_panel(CHANNEL_A)
        self.assertIn(f"ch:dop:{CHANNEL_A}:s", callbacks(markup))
        self.assertIn(f"ch:dop:{CHANNEL_A}:m", callbacks(markup))
        self.assertIn(f"ch:dmd:{CHANNEL_A}", callbacks(markup))

    async def test_open_now_sends_the_channel_content(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        with patch.object(bot, "send_channel_daily", new=AsyncMock()) as sender:
            await press(context, f"ch:dop:{CHANNEL_A}:m")
        sender.assert_awaited_once()
        self.assertEqual(sender.await_args.args[1:], (CHANNEL_A, "m"))
        self.assertIn("أُرسل", context.bot.sent[-1]["text"])

    async def test_media_toggle_is_saved(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        self.assertTrue(bot.store.daily_media(CHANNEL_A))
        await press(FakeContext(), f"ch:dmd:{CHANNEL_A}")
        self.assertFalse(bot.store.daily_media(CHANNEL_A))
        await press(FakeContext(), f"ch:dmd:{CHANNEL_A}")
        self.assertTrue(bot.store.daily_media(CHANNEL_A))

    async def test_channel_daily_sends_text_only_when_media_is_off(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_daily_media(CHANNEL_A, False)
        context = FakeContext()
        with patch.object(bot, "owner_store", SimpleNamespace(
                fast_photo=lambda key: {"file_id": "photo-id"}, audio=lambda kind: {"file_id": "audio-id"})), \
                patch.object(bot, "send_media_by_id", new=AsyncMock()) as media:
            await bot.send_channel_daily(context.bot, CHANNEL_A, "s")
        self.assertEqual(context.bot.photos, [])            # لا صورة
        media.assert_not_awaited()                          # ولا تسجيل
        self.assertTrue(context.bot.sent)                   # النص وحده

    async def test_asr_option_is_offered_and_saved(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        await press(context, f"ch:tm:{CHANNEL_A}")
        self.assertIn(f"ch:tva:{CHANNEL_A}", callbacks(context.bot.sent[-1]["markup"]))


# ------------------------------ 8) تذكير الصيام لكل نوع ------------------------------

class ChannelFastTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_fast_panel_is_per_kind_with_images_and_adjust(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        text, markup = bot.channel_fast_panel(CHANNEL_A)
        self.assertIn(f"ch:fsk:{CHANNEL_A}:f", callbacks(markup))
        self.assertIn(f"ch:fsk:{CHANNEL_A}:w", callbacks(markup))
        self.assertIn(f"ch:fsm:{CHANNEL_A}:f", callbacks(markup))
        self.assertIn(f"ch:fsa:{CHANNEL_A}:up", callbacks(markup))
        self.assertIn(f"ch:fsik:{CHANNEL_A}:f", callbacks(markup))
        self.assertIn(f"ch:fsik:{CHANNEL_A}:w", callbacks(markup))
        self.assertIn("الاثنين والخميس", text)

    async def test_toggle_changes_only_that_kind(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        before_w = bot.store.get_fast(CHANNEL_A, "w")["on"]
        await press(FakeContext(), f"ch:fsk:{CHANNEL_A}:f")
        self.assertTrue(bot.store.get_fast(CHANNEL_A, "f")["on"])
        self.assertEqual(bot.store.get_fast(CHANNEL_A, "w")["on"], before_w)

    async def test_time_is_saved_for_one_kind(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        await press(FakeContext(), f"ch:fsv:{CHANNEL_A}:w:19:30")
        self.assertEqual(bot.store.get_fast(CHANNEL_A, "w")["time"], "19:30")
        self.assertNotEqual(bot.store.get_fast(CHANNEL_A, "f")["time"], "19:30")

    async def test_images_are_per_kind(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        before_w = bot.store.fast_images_for(CHANNEL_A, "w")
        await press(FakeContext(), f"ch:fsik:{CHANNEL_A}:f")
        self.assertFalse(bot.store.fast_images_for(CHANNEL_A, "f"))
        self.assertEqual(bot.store.fast_images_for(CHANNEL_A, "w"), before_w)
        await press(FakeContext(), f"ch:fsik:{CHANNEL_A}:f")
        self.assertTrue(bot.store.fast_images_for(CHANNEL_A, "f"))

    async def test_channel_fast_sends_no_photo_when_that_kind_is_off(self):
        import datetime as _dt
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_fast_images_for(CHANNEL_A, "f", False)
        context = FakeContext()
        with patch.object(bot, "owner_store", SimpleNamespace(fast_photo=lambda key: {"file_id": "p"})):
            await bot.send_channel_fast(context.bot, CHANNEL_A, "f", _dt.date(2027, 1, 4), 0, "غداً")
        self.assertEqual(context.bot.photos, [])
        self.assertTrue(context.bot.sent)

    async def test_day_adjust_stays_within_one_day(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        for _ in range(3):
            await press(FakeContext(), f"ch:fsa:{CHANNEL_A}:up")
        self.assertEqual(bot.store.hijri_adj(CHANNEL_A), 1)
        for _ in range(3):
            await press(FakeContext(), f"ch:fsa:{CHANNEL_A}:dn")
        self.assertEqual(bot.store.hijri_adj(CHANNEL_A), -1)


# ------------------------------ 9) الدولة: GMT يدوي ------------------------------

class ChannelCountryTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_country_keyboard_offers_manual_gmt(self):
        context = FakeContext()
        await press(context, f"ch:tz:{CHANNEL_A}")
        self.assertIn(f"ch:zm:{CHANNEL_A}", callbacks(context.bot.sent[-1]["markup"]))

    async def test_manual_gmt_sets_the_channel_zone(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A)
        update = make_update("+4")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertIn("+4", bot.channel_tz_text(CHANNEL_A))

    async def test_manual_gmt_rejects_nonsense(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A)
        update = make_update("abc")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertIn("الفرق غير صحيح", update.effective_message.replies[-1])


# ------------------------------ 10) راسل المالك ------------------------------

class OwnerMessageTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_panel_has_the_button(self):
        _, markup = bot.channel_panel(CHANNEL_A)
        self.assertIn(f"ch:msg:{CHANNEL_A}", callbacks(markup))

    async def test_pressing_it_waits_for_one_message_with_the_channel_name(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        with patch.object(bot, "channel_title", return_value="قناة الاختبار"):
            await press(context, f"ch:msg:{CHANNEL_A}")
        state = context.application.bot_data["await_owner_msg"][(PRIVATE_CHAT, USER_ID)]
        self.assertIn("قناة الاختبار", state["note"])
        self.assertIn("قناة الاختبار", context.bot.sent[-1]["text"])

    async def test_relayed_message_carries_the_note(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        with patch.object(bot, "channel_title", return_value="قناة الاختبار"):
            await press(context, f"ch:msg:{CHANNEL_A}")
        self.assertIn("note", context.application.bot_data["await_owner_msg"][(PRIVATE_CHAT, USER_ID)])


# ------------------------------ 11) التسمية والنصوص ------------------------------

class LabelsAndMessagesTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    def test_channel_title_falls_back_to_a_readable_label(self):
        title = bot.channel_title(CHANNEL_C)
        self.assertIn(str(CHANNEL_C), title)
        self.assertNotIn("؟", title)

    def test_private_interval_menu_states_the_range(self):
        self.assertIn("1 إلى 100000", bot.INTERVAL_MENU_TEXT)
        self.assertNotIn("فما فوق", bot.INTERVAL_MENU_TEXT)

    def test_interval_panel_and_ask_text_state_the_range(self):
        self.assertIn("1 إلى 100000", bot.CHANNEL_INTERVAL_ASK_TEXT)
        self.assertIn("{title}", bot.CHANNEL_INTERVAL_ASK_TEXT)


class RegressionTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """العيب الحاجز: المساء «بعد أذان العصر» كان يُسقط لوحة القناة (TypeError) فتتعطل بقية الأزرار."""

    async def test_evening_asr_does_not_break_the_panel_or_the_other_buttons(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        with patch.object(bot, "capital_for_spec", return_value="Riyadh"), \
                patch.object(bot, "schedule_daily", new=MagicMock()):
            await press(context, f"ch:tva:{CHANNEL_A}")
            self.assertTrue(bot.store.get_daily(CHANNEL_A, "m")["asr"])
            text, _ = bot.channel_panel(CHANNEL_A)          # كان يسقط هنا
            self.assertIn("بعد أذان العصر", text)
            await press(context, f"ch:op:{CHANNEL_A}")      # اللوحة
            await press(context, f"ch:md:{CHANNEL_A}:j")    # النمط
            await press(context, f"ch:pz:{CHANNEL_A}")      # الإيقاف
        self.assertEqual(bot.store.get_mode(CHANNEL_A), bot.MODE_JUM3A)
        self.assertTrue(bot.store.is_paused(CHANNEL_A))
        self.assertTrue(context.bot.sent)                   # وصلت تأكيدات، لا سقوط

    async def test_panel_survives_a_restart_while_evening_is_asr(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_daily(CHANNEL_A, "m", on=True, asr=True, time_str=None)
        restarted = bot.ChatStore(bot.DATA_FILE, bot.BACKUP_DIR)
        with patch.object(bot, "store", restarted):
            text, _ = bot.channel_panel(CHANNEL_A)
        self.assertIn("بعد أذان العصر", text)

    async def test_back_from_the_interval_screen_edits_the_same_message(self):
        context = FakeContext()
        await press(context, f"ch:ip:{CHANNEL_A}")
        query = await press(context, f"ch:op:{CHANNEL_A}")
        self.assertEqual(context.bot.sent, [])              # لا رسالة جديدة
        self.assertEqual(len(query.edits), 1)

    async def test_custom_value_updates_the_panel_message_in_place(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        await press(context, f"ch:inc:{CHANNEL_A}")
        state = context.application.bot_data["await_time"][(PRIVATE_CHAT, USER_ID)]
        self.assertEqual(state["panel_id"], 1)
        update = make_update("45")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 45)
        self.assertEqual(context.bot.edits[-1]["message_id"], 1)   # نفس رسالة اللوحة
        self.assertIn("45", context.bot.edits[-1]["text"])


class SleepZoneTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """«GMT يدوي» في شاشة النوم يجب أن يعمل فعلاً، لا أن يُحفظ ويُتجاهل."""

    async def test_manual_gmt_wins_over_the_channel_country(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_tz(CHANNEL_A, {"gmt_minutes": 300, "label": "GMT+5"})   # دولة القناة
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A, ctx="sleep")
        update = make_update("+3")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertEqual(bot.store.get_sleep_tz(CHANNEL_A), 3)
        self.assertIn("+3", bot.store.get_sleep_label(CHANNEL_A))
        self.assertIn("+3", context.bot.sent[-1]["text"])       # التأكيد يطابق التسمية

    async def test_country_choice_clears_the_explicit_sleep_zone(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_sleep_zone(CHANNEL_A, 3, "GMT+3")
        await press(FakeContext(), f"ch:zc:{CHANNEL_A}:0")
        spec = bot.make_zone_spec(0)
        self.assertEqual(bot.store.get_sleep_label(CHANNEL_A), bot.spec_label(spec))

    async def test_switching_to_manual_gmt_gives_the_evening_a_real_time(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_daily(CHANNEL_A, "m", on=True, asr=True, time_str=None)
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A)
        update = make_update("+4")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)), \
                patch.object(bot, "schedule_daily", new=MagicMock()), \
                patch.object(bot, "schedule_fast", new=MagicMock()):
            await bot.handle_typed_time(update, context)
        cfg = bot.store.get_daily(CHANNEL_A, "m")
        self.assertFalse(cfg["asr"])
        self.assertEqual(cfg["time"], bot.DEFAULT_DAILY_TIMES["m"])
        self.assertIn("لا يمكن حساب العصر", context.bot.sent[-1]["text"])


class PrivateMenusAsrTest(StoreIsolationMixin, unittest.TestCase):
    """قوائم الخاص نفسها يجب ألا تعرض «مفعّل None» حين يكون المساء «بعد أذان العصر»."""

    def test_private_daily_menu_shows_asr_not_none(self):
        bot.store.register(PRIVATE_CHAT, "مستخدم اختبار", "private")
        bot.store.set_daily(PRIVATE_CHAT, "m", on=True, asr=True, time_str=None)
        markup = bot.daily_menu_keyboard(PRIVATE_CHAT)
        labels_ = labels(markup)
        evening = [x for x in labels_ if "المساء" in x][0]
        self.assertNotIn("None", evening)
        self.assertIn("بعد أذان العصر", evening)

    def test_private_daily_menu_keeps_a_normal_time(self):
        bot.store.register(PRIVATE_CHAT, "مستخدم اختبار", "private")
        bot.store.set_daily(PRIVATE_CHAT, "s", on=True, time_str="06:30", asr=False)
        markup = bot.daily_menu_keyboard(PRIVATE_CHAT)
        morning = [x for x in labels(markup) if "الصباح" in x][0]
        self.assertIn("06:30", morning)

    def test_private_fast_menu_never_shows_none(self):
        bot.store.register(PRIVATE_CHAT, "مستخدم اختبار", "private")
        entry = bot.store.chats[bot.store.key(PRIVATE_CHAT)].setdefault("fast", {}).setdefault("f", {})
        entry["on"] = True
        entry["time"] = None                     # حالة نظرية: مفعّل بلا وقت محفوظ
        # get_fast يعتبر النوع غير مفعّل ما دام لا وقت صالحاً، فلا يظهر «None» في القائمة
        self.assertEqual(bot.fast_kind_line(PRIVATE_CHAT, "f"), "غير مفعّل")
        for label in labels(bot.fast_menu_keyboard(PRIVATE_CHAT)):
            self.assertNotIn("None", label)


class SleepWindowEvaluationTest(StoreIsolationMixin, unittest.TestCase):
    """النافذة تُقيَّم بالتوقيت الصريح للنوم لا بتوقيت دولة القناة."""

    def setUp(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_tz(CHANNEL_A, {"gmt_minutes": 180, "label": "GMT+3"})   # دولة القناة +3
        bot.store.set_sleep_zone(CHANNEL_A, 7, "GMT+7")                        # اختيار صريح +7
        bot.store.set_sleep_window(CHANNEL_A, (23, 0), (6, 0))

    def test_1900Z_is_inside_the_window_by_the_explicit_zone(self):
        now = datetime(2027, 1, 1, 19, 0, tzinfo=timezone.utc)
        self.assertTrue(bot.sleep_active(CHANNEL_A, now))     # 02:00 بـ+7 داخل 23:00-06:00
        bot.store.clear_sleep_zone(CHANNEL_A)                 # لو رجع إلى دولة القناة (+3 = 22:00)
        self.assertFalse(bot.sleep_active(CHANNEL_A, now))    # لكانت خارج النافذة

    def test_1700Z_is_inside_the_window_by_the_explicit_zone(self):
        now = datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc)
        self.assertTrue(bot.sleep_active(CHANNEL_A, now))     # 00:00 بـ+7 داخل 23:00-06:00
        bot.store.clear_sleep_zone(CHANNEL_A)                 # ولو قرأ الدولة (+3 = 20:00)
        self.assertFalse(bot.sleep_active(CHANNEL_A, now))

    def test_the_zone_used_is_the_explicit_one(self):
        spec = bot.store.get_tz_spec(CHANNEL_A, "sleep")
        self.assertEqual(spec["gmt_minutes"], 420)            # 7 ساعات
        self.assertEqual(spec["label"], "GMT+7")
        self.assertEqual(bot.store.get_tz_spec(CHANNEL_A, "daily")["gmt_minutes"], 180)   # الدولة كما هي

    def test_private_daily_menu_keeps_its_own_wording(self):
        bot.store.register(PRIVATE_CHAT, "مستخدم اختبار", "private")
        bot.store.set_daily(PRIVATE_CHAT, "s", on=False)
        morning = [x for x in labels(bot.daily_menu_keyboard(PRIVATE_CHAT)) if "الصباح" in x][0]
        self.assertIn("غير مفعّل", morning)
        self.assertNotIn("متوقف", morning)


class SleepCountryDstTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """اختيار دولة من لوحة النوم يحفظ المنطقة كاملة فتتبع تبديلها الموسمي، لا فرقاً مثبتاً."""

    async def test_egypt_is_stored_as_a_zone_not_a_fixed_offset(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        egypt = next(i for i, (name, _, _) in enumerate(bot.COUNTRIES) if "مصر" in name)
        await press(FakeContext(), f"ch:slzc:{CHANNEL_A}:{egypt}")
        spec = bot.store.get_tz_spec(CHANNEL_A, "sleep")
        self.assertEqual(spec.get("zone"), "Africa/Cairo")
        self.assertNotIn("gmt_minutes", spec)
        self.assertIn("مصر", bot.store.get_sleep_label(CHANNEL_A))

    async def test_window_follows_cairo_summer_and_winter(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        egypt = next(i for i, (name, _, _) in enumerate(bot.COUNTRIES) if "مصر" in name)
        await press(FakeContext(), f"ch:slzc:{CHANNEL_A}:{egypt}")
        bot.store.set_sleep_window(CHANNEL_A, (23, 0), (6, 0))
        winter = datetime(2027, 1, 15, 20, 0, tzinfo=timezone.utc)   # القاهرة +2 = 22:00 خارج النافذة
        summer = datetime(2027, 7, 15, 20, 0, tzinfo=timezone.utc)   # القاهرة +3 = 23:00 داخل النافذة
        self.assertFalse(bot.sleep_active(CHANNEL_A, winter))
        self.assertTrue(bot.sleep_active(CHANNEL_A, summer))
        # ولو ثُبّت الفرق عند +2 لكان الصيف أيضاً 22:00 أي False
        self.assertEqual(bot.sleep_active(CHANNEL_A, datetime(2027, 1, 15, 22, 0, tzinfo=timezone.utc)), True)

    async def test_manual_gmt_still_works_after_the_change(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chgmt", cid=CHANNEL_A, ctx="sleep")
        update = make_update("+7")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        spec = bot.store.get_tz_spec(CHANNEL_A, "sleep")
        self.assertEqual(spec.get("gmt_minutes"), 420)
        self.assertNotIn("zone", spec)


class OwnerIdTest(unittest.TestCase):
    """لا معرّف مالك مضمّن في الكود: البيئة وحدها تحدّده، وبلا قيمة يرفض البوت الإقلاع."""

    def test_parse_returns_none_without_the_variable(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AZKAR_OWNER_ID", None)
            self.assertIsNone(bot._parse_owner_id())

    def test_parse_accepts_a_number(self):
        with patch.dict(os.environ, {"AZKAR_OWNER_ID": "123456789"}):
            self.assertEqual(bot._parse_owner_id(), 123456789)

    def test_parse_rejects_blank_and_junk(self):
        for raw in ("", "   ", "abc", "0", "-5", "12 34"):
            with patch.dict(os.environ, {"AZKAR_OWNER_ID": raw}):
                self.assertIsNone(bot._parse_owner_id(), raw)

    def test_startup_refuses_without_the_variable_and_says_why(self):
        with patch.object(bot, "OWNER_ID", None):
            with self.assertRaises(bot.OwnerIdMissing) as ctx:
                bot.require_owner_id()
        message = str(ctx.exception)
        self.assertIn("AZKAR_OWNER_ID", message)
        self.assertIn("لا توجد قيمة افتراضية", message)

    def test_startup_works_with_the_variable(self):
        with patch.object(bot, "OWNER_ID", 123456789):
            self.assertEqual(bot.require_owner_id(), 123456789)

    def test_main_exits_with_a_clear_message_when_the_id_is_missing(self):
        """main() يجب أن يخرج بالرمز 1 ورسالة واضحة قبل بناء التطبيق."""
        import contextlib
        import io
        printed = io.StringIO()
        with patch.object(bot, "OWNER_ID", None), \
                patch.object(bot, "BOT_TOKEN", "123:abc"), \
                patch.object(bot.sys, "argv", ["azkar_bot11.py"]), \
                contextlib.redirect_stdout(printed):
            with self.assertRaises(SystemExit) as ctx:
                bot.main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("AZKAR_OWNER_ID", printed.getvalue())

    def test_no_real_id_is_left_in_the_repository_files(self):
        import pathlib
        needle = "6515138" + "056"          # مبني من جزأين حتى لا يظهر المعرّف في هذا الملف نفسه
        root = pathlib.Path(__file__).parent
        hits = [p.name for p in sorted(root.glob("*.py")) if needle in p.read_text(encoding="utf-8")]
        env = root / ".env.example"
        if env.exists() and needle in env.read_text(encoding="utf-8"):
            hits.append(env.name)
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
