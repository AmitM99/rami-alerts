"""Drive the handlers with a stand-in for Telegram."""

import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import Forbidden, RetryAfter, TimedOut
from telegram.ext import ApplicationHandlerStop

from rami_alerts import bot, texts
from rami_alerts.__main__ import HideToken
from rami_alerts.bot import THROTTLE_LIMIT, throttle
from rami_alerts.db import Database
from rami_alerts.collect import collect
from rami_alerts.models import TZ, Profile
from rami_alerts.notify import plan


@pytest.fixture
def context(db):
    application = SimpleNamespace(bot_data={"db": db})
    return SimpleNamespace(application=application, user_data={}, bot=AsyncMock())


@pytest.fixture
def chat():
    return SimpleNamespace(id=7, send_message=AsyncMock())


def update(chat, data=None, text=None):
    query = data and SimpleNamespace(data=data, answer=AsyncMock(), edit_message_text=AsyncMock(),
                                     edit_message_reply_markup=AsyncMock())
    message = text and SimpleNamespace(text=text)
    return SimpleNamespace(effective_chat=chat, callback_query=query, effective_message=message)


def sent(chat):
    return [call.args[0] for call in chat.send_message.call_args_list]


async def test_wizard_end_to_end(client, db, context, chat):
    collect(client, db)
    for data in ("w:begin", "t:about:reservist", "n:about"):
        await bot.on_button(update(chat, data), context)
    await bot.on_text(update(chat, text="באר שבע"), context)
    button = chat.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
    await bot.on_button(update(chat, button.callback_data), context)
    for data in ("t:places:2", "n:places", "t:purposes:1", "n:purposes", "n:kinds",
                 "v:budget:0", "v:area:250", "v:apartments:1"):
        await bot.on_button(update(chat, data), context)

    profile = db.profile(7)
    assert profile.reservist and profile.home_town and profile.regions == [2]
    assert (profile.purposes, profile.budget, profile.min_area) == ([1], None, 250)
    assert "draft" not in context.user_data and profile.apartments
    assert any("הפרופיל שלך" in text for text in sent(chat))


async def test_stale_button_is_rejected(db, context, chat):
    await bot.on_button(update(chat, "n:budget"), context)
    assert sent(chat) == [texts.EXPIRED]


async def test_stop_asks_then_deletes(db, context, chat):
    db.save_profile(7, Profile())
    await bot.stop(update(chat), context)
    assert db.profile(7) is not None
    await bot.on_button(update(chat, "s:yes"), context)
    assert db.profile(7) is None


async def test_blocked_user_is_deleted(client, db, context):
    collect(client, db)
    db.save_profile(7, Profile())
    context.bot.send_message.side_effect = Forbidden("blocked")
    await bot.deliver(context)
    assert db.profile(7) is None


async def test_failed_send_is_retried_next_time(client, db, context):
    collect(client, db)
    db.save_profile(7, Profile())
    context.bot.send_message.side_effect = TimedOut()
    await bot.deliver(context)
    context.bot.send_message.side_effect = None
    context.bot.send_message.reset_mock()
    await bot.deliver(context)
    assert context.bot.send_message.await_count > 1


def test_callback_data_fits_telegram_limit():
    for step in bot.STEPS:
        for row in bot.keyboard(step, Profile()).inline_keyboard:
            assert all(len(b.callback_data.encode()) <= 64 for b in row)


def test_app_builds_with_daily_job(tmp_path):
    app = bot.build_app("123:fake-token-for-tests", tmp_path / "x.db")
    assert {job.name for job in app.job_queue.jobs()} == {"daily", "catch-up", "send-13", "send-19"}
    app.bot_data["db"].close()


async def test_forged_button_data_is_ignored(db, context, chat):
    await bot.on_button(update(chat, "w:begin"), context)
    for data in ("t:about:towns", "t:about:__class__", "v:about:5", "a:about:1", "l:x"):
        await bot.on_button(update(chat, data), context)
    assert context.user_data["draft"] == Profile()


async def test_broken_profile_does_not_block_other_users(client, db, context):
    collect(client, db)
    db.save_profile(1, Profile(towns=True))
    db.save_profile(7, Profile())
    await bot.deliver(context)
    assert {call.args[0] for call in context.bot.send_message.call_args_list} == {7}


async def test_saved_town_can_be_removed(client, db, context, chat):
    collect(client, db)
    town = next(iter(db.towns()))
    db.save_profile(7, Profile(towns=[town], home_town=town))
    for data in ("w:begin", "n:about", "c:home", f"r:places:{town}"):
        await bot.on_button(update(chat, data), context)
    draft = context.user_data["draft"]
    assert (draft.towns, draft.home_town) == ([], None)


def test_flooding_chat_is_dropped_without_affecting_others():
    context = SimpleNamespace(application=SimpleNamespace(bot_data={"hits": {}}))

    def update(user):
        return SimpleNamespace(effective_user=SimpleNamespace(id=user))

    async def scenario():
        for _ in range(THROTTLE_LIMIT):
            await throttle(update(1), context)
        with pytest.raises(ApplicationHandlerStop):
            await throttle(update(1), context)
        await throttle(update(2), context)

    asyncio.run(scenario())


def test_texts_are_not_mixed_up():
    assert texts.FOUND.count("{}") == 3 and "{}" not in texts.TOWN_NOT_FOUND


def test_long_telegram_back_off_does_not_hold_up_others(context):
    context.bot.send_message = AsyncMock(side_effect=RetryAfter(300))
    with pytest.raises(RetryAfter):
        asyncio.run(bot._send(context, 7, "x"))
    assert context.bot.send_message.await_count == 1


def test_token_never_reaches_the_log():
    record = logging.LogRecord("t", logging.ERROR, "", 0, "bad url /botSECRET/getMe", None, None)
    assert "SECRET" not in HideToken("SECRET").format(record)


def test_deleted_profile_is_overwritten_on_disk(tmp_path):
    database = Database(tmp_path / "x.db")
    database.save_profile(7, Profile(home_town=987654321))
    database.delete_user(7)
    database.close()
    assert b"987654321" not in (tmp_path / "x.db").read_bytes()


def test_settings_are_saved_and_forged_values_ignored(client, db, context, chat):
    collect(client, db)
    db.save_profile(7, Profile())
    for data in ("p:event:new:0", "p:remind:14:1", "p:hour:19", "p:only:open:1",
                 "p:event:new:0", "p:event:zzz:1", "p:hour:3", "p:remind:999:1", "p:none"):
        asyncio.run(bot.on_button(update(chat, data=data), context))
    saved = db.profile(7)
    assert "new" not in saved.events and saved.reminders == [14, 3]
    assert saved.hour == 19 and saved.only_open


def test_alerts_wait_for_the_chosen_hour(client, db, context):
    collect(client, db)
    db.save_profile(7, Profile(hour=19))
    asyncio.run(bot.deliver(context))  # the test clock stands at noon
    context.bot.send_message.assert_not_awaited()
    db.save_profile(7, Profile(hour=8))
    asyncio.run(bot.deliver(context))
    context.bot.send_message.assert_awaited()


def test_changing_the_filter_keeps_pending_alerts(client, db, context, chat):
    collect(client, db)
    db.save_profile(7, Profile(hour=19))
    pending = plan(db, 7, db.profile(7), db.last_change_id())
    asyncio.run(bot.on_button(update(chat, data="p:only:open:1"), context))
    assert plan(db, 7, db.profile(7), db.last_change_id())
    assert pending


def test_wizard_keeps_alert_settings_changed_meanwhile(client, db, context, chat):
    collect(client, db)
    db.save_profile(7, Profile())
    context.user_data["draft"] = Profile()
    db.save_profile(7, Profile(hour=19, reminders=[7]))
    asyncio.run(bot._finish(update(chat), context))
    assert (db.profile(7).hour, db.profile(7).reminders) == (19, [7])


def test_each_scheduled_time_delivers_once(client, db):
    collect(client, db)
    noon = datetime(2026, 12, 26, 12, tzinfo=TZ)
    db.mark_delivered(7, noon.replace(hour=8, minute=30))
    assert bot._due(db, 7, 8, noon + timedelta(days=1))
    assert not bot._due(db, 7, 19, noon)
    assert bot._due(db, 7, 19, noon + timedelta(hours=13))  # 19:00 was missed, seen at 01:00
