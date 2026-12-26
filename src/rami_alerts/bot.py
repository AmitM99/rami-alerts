"""Telegram front end: profile wizard, commands and the daily job."""

from __future__ import annotations

import asyncio
import time as clock
import logging
from datetime import datetime, time, timedelta
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import (Application, ApplicationBuilder, ApplicationHandlerStop, TypeHandler, CallbackQueryHandler,
                          CommandHandler, ContextTypes, Defaults, MessageHandler, filters)

from . import codes, texts
from .collect import collect
from .db import Database
from .extras import collect_extras, town_key
from .messages import (news_message, odds_message, offers_message, profile_summary,
                       tender_card)
from .models import EVENTS, HOURS, REMINDER_DAYS, TZ, Profile
from .notify import DIGEST_SIZE, VIEWS, matches, new_marks, offers, plan, view
from .rami import RamiClient

log = logging.getLogger(__name__)

STEPS = ("about", "home", "places", "purposes", "kinds", "budget", "area", "apartments")
ABOUT = ("reservist", "active_reservist", "combat_reservist", "homeless", "disability",
         "minority_security")
TOGGLES = {
    "purposes": {group: label for group, (label, _) in codes.PURPOSE_GROUPS.items()},
    "kinds": codes.KINDS,
    "places": codes.REGIONS,
}
AMOUNTS = {"budget": (500_000, 1_000_000, 2_000_000, 4_000_000), "area": (250, 400, 500, 1000)}
LIST_PAGE = 5
SETTING_FIELDS = ("only_open", "only_booklet", "events", "reminders", "hour")
NOT_A_TOWN = "ללא תחום שיפוט"  # areas in the town list where nobody lives
RETRY_SECONDS = 3600
MAX_WAIT = 5  # seconds of Telegram back-off we accept inside a delivery
THROTTLE_LIMIT, THROTTLE_SECONDS = 20, 10
# APScheduler drops a job that starts over a second late unless told otherwise.
LATE_OK = {"misfire_grace_time": None, "coalesce": True}


# Button colors (Bot API styles). Older Telegram apps simply show the default look.
BLUE, GREEN, RED = "primary", "success", "danger"


def _button(label: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data, style=style)


def _rows(buttons: list[InlineKeyboardButton], width: int = 2) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + width] for i in range(0, len(buttons), width)]


def _db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


def keyboard(step: str, draft: Profile, towns: dict[int, str] | None = None) -> InlineKeyboardMarkup:
    towns = towns or {}
    def toggle(on: bool, label: str, data: str) -> InlineKeyboardButton:
        return _button(f"✅ {label}" if on else label, data, GREEN if on else None)

    rows: list[list[InlineKeyboardButton]] = []
    if step == "about":
        # One per row: these labels are cut off when two share a row.
        rows = _rows([toggle(getattr(draft, f), texts.ABOUT[f], f"t:about:{f}")
                      for f in ABOUT], width=1)
    elif step in TOGGLES:
        chosen = draft.regions if step == "places" else getattr(draft, step)
        rows = _rows([toggle(code in chosen, label, f"t:{step}:{code}")
                      for code, label in TOGGLES[step].items()])
        if step == "places":
            rows += _rows([_button(texts.REMOVE_TOWN.format(towns.get(code, code)),
                                   f"r:places:{code}", GREEN) for code in draft.towns])
    elif step == "apartments":
        return InlineKeyboardMarkup([[_button(texts.APARTMENTS_YES, "v:apartments:1", GREEN),
                                      _button(texts.APARTMENTS_NO, "v:apartments:0")]])
    elif step in AMOUNTS:
        template = texts.BUDGET_OPTION if step == "budget" else texts.AREA_OPTION
        rows = _rows([_button(template.format(v), f"v:{step}:{v}") for v in AMOUNTS[step]])
        rows.append([_button(texts.NO_LIMIT, f"v:{step}:0", BLUE)])
        return InlineKeyboardMarkup(rows)
    if step == "home" and draft.home_town:
        name = towns.get(draft.home_town, draft.home_town)
        rows.append([_button(texts.CLEAR_HOME.format(name), "c:home", RED)])
    skip = step == "home" and not draft.home_town
    rows.append([_button(texts.SKIP if skip else texts.NEXT, f"n:{step}", BLUE)])
    return InlineKeyboardMarkup(rows)


async def _show(update: Update, context: ContextTypes.DEFAULT_TYPE, step: str) -> None:
    context.user_data["step"] = step
    draft = context.user_data["draft"]
    await update.effective_chat.send_message(
        texts.QUESTIONS[step], reply_markup=keyboard(step, draft, _db(context).towns()))


async def _advance(update: Update, context: ContextTypes.DEFAULT_TYPE, step: str) -> None:
    index = STEPS.index(step) + 1
    if index < len(STEPS):
        await _show(update, context, STEPS[index])
    else:
        await _finish(update, context)


def _mark_current(db: Database, chat_id: int, profile: Profile) -> list:
    """Everything that already matches is available through /list; alerts are for what is new."""
    found = matches(db, profile)
    now = datetime.now(TZ)
    for tender, _ in found:
        for tender_id, kind in new_marks(tender, now):
            db.mark_sent(chat_id, tender_id, kind)
    for item in db.items("offer") + db.items("news"):
        db.mark_item_sent(chat_id, item["id"])
    return found


async def _finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db, chat_id = _db(context), update.effective_chat.id
    profile = context.user_data.pop("draft")
    context.user_data.pop("step", None)
    if saved := db.profile(chat_id):
        for name in SETTING_FIELDS:
            setattr(profile, name, getattr(saved, name))
    db.save_profile(chat_id, profile)
    db.mark_delivered(chat_id, datetime.now(TZ))
    await update.effective_chat.send_message(profile_summary(profile, db.towns()))
    found = _mark_current(db, chat_id, profile)
    if not db.active_tenders():
        await update.effective_chat.send_message(texts.NO_DATA_YET)
    elif not found:
        await update.effective_chat.send_message(texts.NO_MATCHES)
    else:
        await _send_page(update, context, 0)


async def _send_page(update: Update, context: ContextTypes.DEFAULT_TYPE, offset: int,
                     name: str = "all") -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    found = view(matches(db, profile), name)
    if not found:
        await update.effective_chat.send_message(
            texts.NO_MATCHES if name == "all" else texts.VIEW_EMPTY)
        return
    if offset == 0 and name == "all":
        now = datetime.now(TZ)
        ready = sum(tender.is_open(now) for tender, _ in found)
        await update.effective_chat.send_message(
            texts.FOUND.format(len(found), ready, len(found) - ready))
    for tender, result in found[offset:offset + LIST_PAGE]:
        await update.effective_chat.send_message(tender_card(tender, result))
    left = len(found) - offset - LIST_PAGE
    if left > 0:
        more = _button(texts.MORE, f"l:{name}:{offset + LIST_PAGE}", BLUE)
        await update.effective_chat.send_message(
            texts.MORE_LEFT.format(left), reply_markup=InlineKeyboardMarkup([[more]]))


def settings_keyboard(profile: Profile) -> InlineKeyboardMarkup:
    def toggle(on: bool, label: str, data: str) -> InlineKeyboardButton:
        # The data says what a tap should result in, so an outdated message cannot invert it.
        return _button(f"✅ {label}" if on else label, f"{data}:{int(not on)}",
                       GREEN if on else None)

    def header(label: str) -> list[InlineKeyboardButton]:
        return [_button(label, "p:none")]

    rows = [header(texts.SETTINGS_EVENTS)]
    rows += _rows([toggle(e in profile.events, texts.EVENT_LABELS[e], f"p:event:{e}")
                   for e in EVENTS], width=1)  # cut off when two share a row
    rows.append(header(texts.SETTINGS_REMINDERS))
    rows += _rows([toggle(d in profile.reminders, texts.REMINDER_LABELS[d], f"p:remind:{d}")
                   for d in REMINDER_DAYS])
    rows.append(header(texts.SETTINGS_HOUR))
    rows.append([_button(f"✅ {h:02}:00" if h == profile.hour else f"{h:02}:00", f"p:hour:{h}",
                         GREEN if h == profile.hour else None) for h in HOURS])
    rows.append(header(texts.SETTINGS_FILTER))
    rows.append([toggle(profile.only_open, texts.ONLY_OPEN, "p:only:open")])
    rows.append([toggle(profile.only_booklet, texts.ONLY_BOOKLET, "p:only:booklet")])
    rows.append([_button(texts.SETTINGS_DONE, "p:done", BLUE)])
    return InlineKeyboardMarkup(rows)


async def show_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    profile = _db(context).profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    await update.effective_chat.send_message(texts.SETTINGS,
                                             reply_markup=settings_keyboard(profile))


async def _change_setting(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str) -> None:
    db, chat_id = _db(context), update.effective_chat.id
    query = update.callback_query
    profile = db.profile(chat_id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    group, _, value = data.partition(":")
    if group == "done":
        await query.edit_message_text(texts.SETTINGS_SAVED)
        return
    value, _, wanted = value.partition(":")
    on = wanted == "1"
    before = {tender.id for tender, _ in matches(db, profile)}
    if group == "hour" and value in map(str, HOURS) and not wanted:
        profile.hour = int(value)
    elif wanted not in ("0", "1"):
        return  # a section title or forged data
    elif group == "event" and value in EVENTS:
        profile.events = [e for e in EVENTS if (on if e == value else e in profile.events)]
    elif group == "remind" and value in map(str, REMINDER_DAYS):
        profile.reminders = [d for d in REMINDER_DAYS
                             if (on if d == int(value) else d in profile.reminders)]
    elif group == "only" and value == "open":
        profile.only_open = on
    elif group == "only" and value == "booklet":
        profile.only_booklet = on
    else:
        return
    db.save_profile(chat_id, profile)
    # A wider filter must not flood with what was hidden until now. Pending alerts stay pending.
    now = datetime.now(TZ)
    for tender, _ in matches(db, profile):
        if tender.id not in before:
            for tender_id, kind in new_marks(tender, now):
                db.mark_sent(chat_id, tender_id, kind)
    try:
        await query.edit_message_reply_markup(settings_keyboard(profile))
    except BadRequest:  # "message is not modified"
        pass


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(
        texts.WELCOME,
        reply_markup=InlineKeyboardMarkup([[_button(texts.BEGIN, "w:begin", GREEN)]]))


async def show_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    await update.effective_chat.send_message(
        profile_summary(profile, db.towns()),
        reply_markup=InlineKeyboardMarkup([[_button(texts.EDIT, "w:begin", BLUE)]]))


async def list_matches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    found = matches(db, profile)
    filtered = profile.only_open or profile.only_booklet
    if not found:
        settings = InlineKeyboardMarkup([[_button(texts.SETTINGS_BUTTON, "p:open")]])
        await update.effective_chat.send_message(
            texts.NO_MATCHES + ("\n" + texts.SAVED_FILTER_NOTE if filtered else ""),
            reply_markup=settings if filtered else None)
        return
    buttons = [_button(f"{label} ({len(view(found, name))})", f"l:{name}:0",
                       BLUE if name == "all" else None)
               for name, label in texts.VIEW_LABELS.items()]
    rows = _rows(buttons, width=1)
    rows.append([_button(texts.SETTINGS_BUTTON, "p:open")])
    text = texts.VIEW_PICK.format(len(found))
    if filtered:
        text += "\n" + texts.SAVED_FILTER_NOTE
    await update.effective_chat.send_message(text, reply_markup=InlineKeyboardMarkup(rows))


async def news(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id) or Profile()
    found = offers(db, profile)[:DIGEST_SIZE]
    if found:
        await update.effective_chat.send_message(offers_message(found))
    latest = db.items("news")[:DIGEST_SIZE]
    await update.effective_chat.send_message(news_message(latest) if latest else texts.NO_NEWS)


async def odds(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    town = " ".join(context.args or [])
    if not town:
        await update.effective_chat.send_message(texts.ODDS_USAGE)
        return
    stats = _db(context).get_meta("town_stats", {})
    wanted = town_key(town)
    found = stats.get(wanted) or next(
        (entry for key, entry in sorted(stats.items()) if len(wanted) >= 3 and wanted in key), None)
    await update.effective_chat.send_message(odds_message(found) if found else texts.ODDS_NONE)


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(
        texts.STOP_CONFIRM,
        reply_markup=InlineKeyboardMarkup(
            [[_button(texts.STOP_YES, "s:yes", RED), _button(texts.STOP_NO, "s:no")]]))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(texts.HELP)


def _valid(action: str, step: str, value: str) -> bool:
    """Callback data comes from the client, so accept only what our keyboards can send."""
    if action == "n":
        return True
    if action == "c":
        return step == "home"
    if action == "t" and step == "about":
        return value in ABOUT
    if not value.isdigit():
        return False
    if action == "t":
        return int(value) in TOGGLES.get(step, {})
    if action == "v" and step == "apartments":
        return int(value) in (0, 1)
    if action == "v":
        return step in AMOUNTS and int(value) in (0, *AMOUNTS[step])
    return (action, step) in (("h", "home"), ("a", "places"), ("r", "places"))


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action, _, rest = query.data.partition(":")

    if action == "w":
        saved = _db(context).profile(update.effective_chat.id)
        context.user_data["draft"] = saved or Profile()
        await _show(update, context, STEPS[0])
    elif action == "l":
        name, _, offset = rest.partition(":")
        if name.isdecimal():  # a button sent before the lists had names
            name, offset = "all", name
        if name in VIEWS and offset.isdecimal():
            await _send_page(update, context, int(offset), name)
    elif action == "p":
        if rest == "open":
            await show_settings(update, context)
        else:
            await _change_setting(update, context, rest)
    elif action == "s":
        if rest == "yes":
            _db(context).delete_user(update.effective_chat.id)
            context.user_data.clear()
            await query.edit_message_text(texts.STOPPED)
        else:
            await query.edit_message_text(texts.STOP_KEPT)
    else:
        step, _, value = rest.partition(":")
        draft = context.user_data.get("draft")
        # Buttons of an old message, or from before a restart.
        if draft is None or step != context.user_data.get("step"):
            await update.effective_chat.send_message(texts.EXPIRED)
            return
        if not _valid(action, step, value):
            return
        towns = _db(context).towns()
        if action == "n":
            await _advance(update, context, step)
        elif action == "c":
            draft.home_town = None
            await _advance(update, context, step)
        elif action == "v":
            if step == "apartments":
                draft.apartments = value == "1"
            else:
                setattr(draft, "budget" if step == "budget" else "min_area", int(value) or None)
            await _advance(update, context, step)
        elif action == "h":
            if int(value) in towns:
                draft.home_town = int(value)
                await _advance(update, context, step)
        elif action == "a":
            if int(value) in towns and int(value) not in draft.towns:
                draft.towns.append(int(value))
            await update.effective_chat.send_message(
                texts.TOWN_ADDED, reply_markup=keyboard(step, draft, towns))
        else:
            if action == "r":
                if int(value) in draft.towns:
                    draft.towns.remove(int(value))
            elif step == "about":
                setattr(draft, value, not getattr(draft, value))
            else:
                chosen = draft.regions if step == "places" else getattr(draft, step)
                code = int(value)
                chosen.remove(code) if code in chosen else chosen.append(code)
            await query.edit_message_reply_markup(keyboard(step, draft, towns))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Free text is only used to search for a town, in the two steps that ask for one."""
    step = context.user_data.get("step")
    if step not in ("home", "places"):
        await update.effective_chat.send_message(texts.HELP)
        return
    wanted = update.effective_message.text.strip()
    towns = _db(context).towns()
    hits = sorted((name != wanted, not name.startswith(wanted), name, code)
                  for code, name in towns.items()
                  if len(wanted) >= 2 and wanted in name and not name.startswith(NOT_A_TOWN))[:8]
    if not hits:
        await update.effective_chat.send_message(texts.TOWN_NOT_FOUND)
        return
    action = "h" if step == "home" else "a"
    buttons = [_button(name, f"{action}:{step}:{code}") for *_, name, code in hits]
    await update.effective_chat.send_message(
        texts.TOWN_PICK, reply_markup=InlineKeyboardMarkup(_rows(buttons)))


def refresh(path: Path) -> None:
    db = Database(path)
    try:
        collect_extras(db)  # never raises for a source that is down
        collect(RamiClient(), db)
    finally:
        db.close()


async def _send(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    try:
        await context.bot.send_message(chat_id, text)
    except RetryAfter as error:
        wait = error.retry_after
        seconds = getattr(wait, "total_seconds", lambda: wait)()
        if seconds > MAX_WAIT:
            raise  # do not hold up everyone else; unsent messages go out on the next run
        await asyncio.sleep(seconds)
        if _db(context).profile(chat_id) is None:
            return
        await context.bot.send_message(chat_id, text)


async def _deliver_to(context: ContextTypes.DEFAULT_TYPE, chat_id: int, profile: Profile,
                      cursor: int) -> None:
    db = _db(context)
    profile = db.profile(chat_id)  # it may have changed, or be gone, since the run started
    if profile is None:
        return
    latest = db.last_change_id()
    messages = plan(db, chat_id, profile, cursor, latest=latest)
    for message in messages:
        if db.profile(chat_id) is None:  # /stop arrived while we were sending
            return
        await _send(context, chat_id, message.text)
        if db.profile(chat_id) is None:
            return
        for tender_id, kind in message.marks:
            db.mark_sent(chat_id, tender_id, kind)
        for item_id in message.items:
            db.mark_item_sent(chat_id, item_id)
        if message.cursor is not None:
            db.set_change_cursor(chat_id, message.cursor)
    if not any(m.cursor is not None for m in messages):
        db.set_change_cursor(chat_id, latest)
    db.mark_delivered(chat_id, datetime.now(TZ))


def _due(db: Database, chat_id: int, hour: int, now: datetime) -> bool:
    """A scheduled time passed since the last delivery, or new data arrived after today's."""
    last = db.delivered_at(chat_id)
    if last is None:
        return now.hour >= hour
    slot = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if slot > now:
        return last < slot - timedelta(days=1)  # yesterday's was missed
    collected = db.collected_at()
    return last < slot or bool(collected and collected > last)


async def deliver(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    for chat_id, profile, cursor in db.users():
        now = datetime.now(TZ)
        if not _due(db, chat_id, profile.hour, now):
            continue
        try:
            await _deliver_to(context, chat_id, profile, cursor)
        except Forbidden:  # the user blocked the bot
            db.delete_user(chat_id)
        except TelegramError as error:
            log.warning("delivery failed: %s", type(error).__name__)
        except Exception:  # one broken profile must not silence everyone else
            log.exception("delivery failed")


async def daily(context: ContextTypes.DEFAULT_TYPE) -> None:
    lock = context.application.bot_data["lock"]
    if lock.locked() and not (context.job and context.job.name == "retry"):
        return
    async with lock:
        try:
            await asyncio.to_thread(refresh, context.application.bot_data["db_path"])
        except Exception:
            log.exception("collection failed")
            if context.job and context.job.name != "retry":
                context.job_queue.run_once(daily, when=RETRY_SECONDS, name="retry",
                                           job_kwargs=LATE_OK)
        # Also after a failure: closing reminders only need what is already stored.
        await deliver(context)


async def send_due(context: ContextTypes.DEFAULT_TYPE) -> None:
    """The later hours: nothing new is collected, only delivered."""
    async with context.application.bot_data["lock"]:
        await deliver(context)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.warning("handler failed: %s", type(context.error).__name__)


async def describe(app: Application) -> None:
    """Keep the command menu and the bot's description in step with the code."""
    try:
        await app.bot.set_my_commands(texts.COMMANDS)
        await app.bot.set_my_description(texts.DESCRIPTION)
    except TelegramError as error:
        log.warning("could not update bot description: %s", type(error).__name__)


async def throttle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Updates are handled one at a time, so one chat must not be able to fill the queue."""
    if update.effective_user is None:
        return
    hits = context.application.bot_data["hits"]
    now = clock.monotonic()
    recent = [t for t in hits.get(update.effective_user.id, []) if now - t < THROTTLE_SECONDS]
    if len(recent) >= THROTTLE_LIMIT:
        raise ApplicationHandlerStop
    hits[update.effective_user.id] = recent + [now]


def build_app(token: str, db_path: Path) -> Application:
    app = (ApplicationBuilder().token(token).post_init(describe)
           .defaults(Defaults(parse_mode=ParseMode.HTML,
                              link_preview_options=LinkPreviewOptions(is_disabled=True)))
           .build())
    db = Database(db_path)
    app.bot_data.update(db=db, db_path=db_path, lock=asyncio.Lock(), hits={})
    app.add_handler(TypeHandler(Update, throttle), group=-1)
    private = filters.ChatType.PRIVATE
    for name, handler in (("start", start), ("profile", show_profile), ("list", list_matches),
                          ("alerts", show_settings),
                          ("news", news), ("odds", odds),
                          ("stop", stop), ("help", help_command)):
        app.add_handler(CommandHandler(name, handler, filters=private))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    app.job_queue.run_daily(daily, time(hour=HOURS[0], tzinfo=TZ), job_kwargs=LATE_OK)
    for hour in HOURS[1:]:
        app.job_queue.run_daily(send_due, time(hour=hour, tzinfo=TZ), name=f"send-{hour}",
                                job_kwargs=LATE_OK)
    collected = db.collected_at()
    if collected is None or datetime.now(TZ) - collected > timedelta(hours=24):
        app.job_queue.run_once(daily, when=1, name="catch-up", job_kwargs=LATE_OK)
    return app
