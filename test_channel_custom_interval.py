"""اختبارات «الوقت المخصص» في إعدادات القناة (بوت الأذكار).

تشغيلها من جذر المستودع:
    python -m unittest test_channel_custom_interval -v

لا تحتاج شبكة ولا توكن: كل نداءات تيليجرام مستبدلة بكائنات وهمية، وملف البيانات
يُكتب في مجلد مؤقت (AZKAR_DATA_DIR) حتى لا يُلمس /data الحقيقي.
"""
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

_TMP = tempfile.mkdtemp(prefix="azkar-tests-")
os.environ["AZKAR_DATA_DIR"] = _TMP          # قبل الاستيراد: كل الكتابة في مجلد مؤقت
os.environ.setdefault("BOT_TOKEN", "")

import azkar_bot11 as bot  # noqa: E402

PRIVATE_CHAT = 1000000001         # محادثة خاص وهمية للاختبار
USER_ID = 1000000002              # معرّف مستخدم وهمي للاختبار
CHANNEL_A = -1001111222333        # قناة وهمية للاختبار
CHANNEL_B = -1004445556667
CHANNEL_C = -1009998887776


# ------------------------------ كائنات وهمية ------------------------------

class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.reply_to_message = None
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


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append({"chat_id": chat_id, "text": text, "markup": kwargs.get("reply_markup")})
        return SimpleNamespace(message_id=1000 + len(self.sent))


class FakeApplication:
    def __init__(self):
        self.job_queue = FakeJobQueue()
        self.bot_data = {}


class FakeContext:
    def __init__(self):
        self.bot = FakeBot()
        self.application = FakeApplication()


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


class StoreIsolationMixin:
    """يمسح مفاتيح الاختبار من السجل حتى لا تتأثر اختبارات بعضها."""

    def tearDown(self):
        for cid in (CHANNEL_A, CHANNEL_B, CHANNEL_C):
            bot.store.chats.pop(bot.store.key(cid), None)
        bot.store.save()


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


# ------------------------------ 3) اللوحة والأزرار ------------------------------

class ChannelPanelTest(StoreIsolationMixin, unittest.TestCase):
    def test_panel_has_custom_interval_button(self):
        text, markup = bot.channel_panel(CHANNEL_A)
        self.assertIn(f"ch:inc:{CHANNEL_A}", callbacks(markup))
        self.assertIn("وقت مخصص ✍️", labels(markup))

    def test_panel_keeps_the_three_presets(self):
        _, markup = bot.channel_panel(CHANNEL_A)
        for minutes in bot.INTERVAL_CHOICES:
            self.assertIn(f"ch:in:{CHANNEL_A}:{minutes}", callbacks(markup))

    def test_panel_shows_custom_value_in_words(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 2)
        text, _ = bot.channel_panel(CHANNEL_A)
        self.assertIn("• المدة: كل دقيقتين", text)
        bot.store.set_interval(CHANNEL_A, 100000)
        text, _ = bot.channel_panel(CHANNEL_A)
        self.assertIn("• المدة: كل 100000 دقيقة", text)

    def test_dhikr_interval_menu_has_custom_button(self):
        markup = bot.channel_interval_markup(CHANNEL_A, 3)   # تُعيد اللوحة وحدها
        self.assertIn(f"ch:ikic:{CHANNEL_A}:3", callbacks(markup))
        self.assertIn(f"ch:op:{CHANNEL_A}", callbacks(markup))   # الرجوع باقٍ

    def test_callback_data_fits_telegram_limit(self):
        payload = f"ch:ikic:{CHANNEL_A}:{len(bot.ADHKAR) - 1}"
        self.assertLessEqual(len(payload.encode("utf-8")), 64)


# ------------------------------ 4) الكتابة والتطبيق ------------------------------

class TypedChannelIntervalTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def run_typed(self, text, can_manage=True, state_kwargs=None):
        context = FakeContext()
        state = pending_state(context, **(state_kwargs or {}))
        update = make_update(text)
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=can_manage)):
            handled = await bot.handle_typed_time(update, context)
        return handled, update, context, state

    async def test_valid_value_is_saved_and_scheduled(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, update, context, state = await self.run_typed("45", state_kwargs={"cid": CHANNEL_A})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 45)
        self.assertEqual(context.application.job_queue.repeats[-1]["chat_id"], CHANNEL_A)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 45 * 60)
        self.assertNotIn((PRIVATE_CHAT, USER_ID), context.application.bot_data["await_time"])
        self.assertIn("✅ تم ضبط مدة التذكير في القناة", context.bot.sent[-1]["text"])
        self.assertEqual(update.effective_message.replies, [])

    async def test_lower_bound_one_is_accepted(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, _, context, _ = await self.run_typed("1", state_kwargs={"cid": CHANNEL_A})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 1)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 60)

    async def test_upper_bound_100000_is_accepted(self):
        bot.store.register(CHANNEL_B, "قناة اختبار", "channel")
        handled, _, context, _ = await self.run_typed("100000", state_kwargs={"cid": CHANNEL_B})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_B), 100000)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 100000 * 60)

    async def test_rejects_out_of_range_and_keeps_previous_value(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 30)
        for bad in ("0", "100001", "999999", "-3", "5.5"):
            handled, update, context, _ = await self.run_typed(bad, state_kwargs={"cid": CHANNEL_A})
            self.assertTrue(handled, bad)
            self.assertEqual(bot.store.get_interval(CHANNEL_A), 30, bad)
            self.assertIn("العدد غير صحيح", update.effective_message.replies[-1])
            self.assertEqual(context.bot.sent, [])
            # الحالة تبقى قائمة حتى يصحّح المستخدم
            self.assertIn((PRIVATE_CHAT, USER_ID), context.application.bot_data["await_time"])

    async def test_rejects_empty_and_letters(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        for bad in ("   ", "abc", "45 دقيقة", "أربعون"):
            handled, update, context, _ = await self.run_typed(bad, state_kwargs={"cid": CHANNEL_A})
            self.assertTrue(handled, bad)
            self.assertEqual(bot.store.get_interval(CHANNEL_A), 5, bad)
            self.assertIn("العدد غير صحيح", update.effective_message.replies[-1])

    async def test_empty_message_is_not_treated_as_an_answer(self):
        """رسالة بلا نص لا تصل إلى الفرع أصلاً (البوت يتجاهلها)، ولا يتغير شيء."""
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, _, _, _ = await self.run_typed("", state_kwargs={"cid": CHANNEL_A})
        self.assertFalse(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    async def test_person_without_channel_rights_changes_nothing(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 30)
        handled, update, _, _ = await self.run_typed("7", can_manage=False, state_kwargs={"cid": CHANNEL_A})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 30)
        self.assertIn("لم تعد تحت إدارتك", update.effective_message.replies[-1])

    async def test_expired_prompt_is_ignored(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        handled, _, _, _ = await self.run_typed("7", state_kwargs={"cid": CHANNEL_A, "minutes_left": -1})
        self.assertFalse(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    async def test_no_prompt_at_all_is_ignored(self):
        context = FakeContext()
        update = make_update("7")
        handled = await bot.handle_typed_time(update, context)
        self.assertFalse(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 5)

    async def test_typed_value_for_chosen_dhikr_in_channel(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        handled, _, context, _ = await self.run_typed(
            "60", state_kwargs={"what": "chikinterval", "cid": CHANNEL_C, "ik": 3})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_C), 60)
        self.assertEqual(bot.store.get_mode(CHANNEL_C), bot.MODE_IKHTIYAR)
        self.assertEqual(bot.store.chats[bot.store.key(CHANNEL_C)]["chosen"], 3)
        self.assertEqual(context.application.job_queue.repeats[-1]["interval"], 60 * 60)

    async def test_dhikr_interval_rejects_bad_index(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        handled, update, _, _ = await self.run_typed(
            "60", state_kwargs={"what": "chikinterval", "cid": CHANNEL_C, "ik": len(bot.ADHKAR) + 5})
        self.assertTrue(handled)
        self.assertEqual(bot.store.get_interval(CHANNEL_C), 5)
        self.assertIn("الذكر المختار لم يعد صالحاً", update.effective_message.replies[-1])


# ------------------------------ 5) زر «وقت مخصص» يفتح الكتابة ------------------------------

class CustomButtonTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_button_asks_for_a_number_and_registers_pending_state(self):
        context = FakeContext()
        update = SimpleNamespace(
            callback_query=SimpleNamespace(answer=AsyncMock()),
            effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private"),
            effective_user=SimpleNamespace(id=USER_ID),
            effective_message=FakeMessage(""),
        )
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.channel_button(update, context, f"ch:inc:{CHANNEL_A}")
        state = context.application.bot_data["await_time"][(PRIVATE_CHAT, USER_ID)]
        self.assertEqual(state["what"], "chinterval")
        self.assertEqual(state["cid"], CHANNEL_A)
        self.assertIn("1 إلى 100000", context.bot.sent[-1]["text"])

    async def test_dhikr_button_asks_and_carries_the_index(self):
        context = FakeContext()
        update = SimpleNamespace(
            callback_query=SimpleNamespace(answer=AsyncMock()),
            effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private"),
            effective_user=SimpleNamespace(id=USER_ID),
            effective_message=FakeMessage(""),
        )
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.channel_button(update, context, f"ch:ikic:{CHANNEL_A}:4")
        state = context.application.bot_data["await_time"][(PRIVATE_CHAT, USER_ID)]
        self.assertEqual(state["what"], "chikinterval")
        self.assertEqual(state["cid"], CHANNEL_A)
        self.assertEqual(state["ik"], 4)


class PresetButtonsStillWorkTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """أزرار 5/10/30 في لوحة القناة يجب أن تبقى تعمل كما كانت بعد إضافة «وقت مخصص»."""

    async def press(self, data):
        context = FakeContext()
        update = SimpleNamespace(
            callback_query=SimpleNamespace(answer=AsyncMock()),
            effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private"),
            effective_user=SimpleNamespace(id=USER_ID),
            effective_message=FakeMessage(""),
        )
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.channel_button(update, context, data)
        return context

    async def test_each_preset_sets_the_interval_and_reschedules(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        for minutes in (5, 10, 30):
            context = await self.press(f"ch:in:{CHANNEL_A}:{minutes}")
            self.assertEqual(bot.store.get_interval(CHANNEL_A), minutes)
            self.assertEqual(context.application.job_queue.repeats[-1]["chat_id"], CHANNEL_A)
            self.assertEqual(context.application.job_queue.repeats[-1]["interval"], minutes * 60)
            self.assertIn("✅ تم", context.bot.sent[-1]["text"])

    async def test_preset_value_replaces_a_custom_one(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 4321)
        await self.press(f"ch:in:{CHANNEL_A}:10")
        self.assertEqual(bot.store.get_interval(CHANNEL_A), 10)

    async def test_out_of_range_preset_is_ignored(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        bot.store.set_interval(CHANNEL_A, 7)
        for bad in ("100001", "0", "abc"):
            await self.press(f"ch:in:{CHANNEL_A}:{bad}")
            self.assertEqual(bot.store.get_interval(CHANNEL_A), 7, bad)


class PromptTextTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """نص الطلب يحمل اسم القناة، ونص الرفض واحد في القناة والخاص."""

    async def test_prompt_names_the_channel(self):
        context = FakeContext()
        update = SimpleNamespace(
            callback_query=SimpleNamespace(answer=AsyncMock()),
            effective_chat=SimpleNamespace(id=PRIVATE_CHAT, type="private"),
            effective_user=SimpleNamespace(id=USER_ID),
            effective_message=FakeMessage(""),
        )
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)), \
                patch.object(bot, "channel_title", return_value="قناة الاختبار"):
            await bot.channel_button(update, context, f"ch:inc:{CHANNEL_A}")
        text = context.bot.sent[-1]["text"]
        self.assertIn("قناة الاختبار", text)
        self.assertIn("1 إلى 100000", text)

    async def test_rejection_text_is_used_verbatim_by_both_paths(self):
        """لا مقارنة شكلية: النص المشترك يذكر الحدين، والمساران يردّان به حرفياً."""
        self.assertIn("1", bot.INTERVAL_BAD_TEXT)
        self.assertIn("100000", bot.INTERVAL_BAD_TEXT)
        self.assertNotIn("فما فوق", bot.INTERVAL_BAD_TEXT)
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chinterval", cid=CHANNEL_A)
        update = make_update("100001")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        self.assertEqual(update.effective_message.replies[-1], bot.INTERVAL_BAD_TEXT)
        context2 = FakeContext()
        pending_state(context2, what="interval")
        update2 = make_update("100001")
        await bot.handle_typed_time(update2, context2)
        self.assertEqual(update2.effective_message.replies[-1], bot.INTERVAL_BAD_TEXT)

    async def test_private_and_channel_use_the_same_rejection_text(self):
        bot.store.register(CHANNEL_A, "قناة اختبار", "channel")
        # القناة
        context = FakeContext()
        pending_state(context, what="chinterval", cid=CHANNEL_A)
        update = make_update("0")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        channel_reply = update.effective_message.replies[-1]
        # الخاص
        context2 = FakeContext()
        pending_state(context2, what="interval")
        update2 = make_update("0")
        await bot.handle_typed_time(update2, context2)
        private_reply = update2.effective_message.replies[-1]
        self.assertEqual(channel_reply, private_reply)
        self.assertEqual(channel_reply, bot.INTERVAL_BAD_TEXT)


class LabelsAndMessagesTest(StoreIsolationMixin, unittest.IsolatedAsyncioTestCase):
    """تسمية القناة ورسائل الرفض المميّزة."""

    def test_channel_title_falls_back_to_a_readable_label(self):
        title = bot.channel_title(CHANNEL_C)
        self.assertIn(str(CHANNEL_C), title)
        self.assertNotIn("؟", title)

    async def test_dhikr_index_problem_has_its_own_message(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chikinterval", cid=CHANNEL_C, ik=len(bot.ADHKAR) + 3)
        update = make_update("60")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=True)):
            await bot.handle_typed_time(update, context)
        reply = update.effective_message.replies[-1]
        self.assertIn("الذكر المختار", reply)
        self.assertNotIn("لم تعد تحت إدارتك", reply)
        self.assertEqual(bot.store.get_interval(CHANNEL_C), 5)

    async def test_lost_rights_has_the_rights_message(self):
        bot.store.register(CHANNEL_C, "قناة اختبار", "channel")
        context = FakeContext()
        pending_state(context, what="chikinterval", cid=CHANNEL_C, ik=2)
        update = make_update("60")
        with patch.object(bot, "can_manage_channel", new=AsyncMock(return_value=False)):
            await bot.handle_typed_time(update, context)
        reply = update.effective_message.replies[-1]
        self.assertIn("لم تعد تحت إدارتك", reply)
        self.assertNotIn("الذكر المختار", reply)

    def test_private_interval_menu_states_the_range(self):
        self.assertIn("1 إلى 100000", bot.INTERVAL_MENU_TEXT)
        self.assertNotIn("فما فوق", bot.INTERVAL_MENU_TEXT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
