"""Telegram front end: profile wizard, commands and the daily job."""

from __future__ import annotations

import asyncio
import logging
from datetime import time
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler,
                          CommandHandler, ContextTypes, Defaults, MessageHandler, filters)

from . import codes, texts
from .collect import collect
from .db import Database
from .messages import profile_summary, tender_card
from .models import TZ, Profile
from .notify import matches, plan
from .rami import RamiClient

log = logging.getLogger(__name__)

STEPS = ("about", "home", "places", "purposes", "kinds", "budget", "area")
ABOUT = ("reservist", "active_reservist", "combat_reservist", "homeless", "disability",
         "minority_security")
TOGGLES = {"purposes": codes.PURPOSES, "kinds": codes.KINDS, "places": codes.REGIONS}
AMOUNTS = {"budget": (500_000, 1_000_000, 2_000_000, 4_000_000), "area": (250, 400, 500, 1000)}
LIST_PAGE = 5


def _button(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)


def _rows(buttons: list[InlineKeyboardButton], width: int = 2) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + width] for i in range(0, len(buttons), width)]


def _db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


def keyboard(step: str, draft: Profile) -> InlineKeyboardMarkup:
    def mark(on: bool, label: str) -> str:
        return f"✅ {label}" if on else label

    rows: list[list[InlineKeyboardButton]] = []
    if step == "about":
        rows = _rows([_button(mark(getattr(draft, f), texts.ABOUT[f]), f"t:about:{f}")
                      for f in ABOUT])
    elif step in TOGGLES:
        chosen = draft.regions if step == "places" else getattr(draft, step)
        rows = _rows([_button(mark(code in chosen, label), f"t:{step}:{code}")
                      for code, label in TOGGLES[step].items() if code not in (0, 8)])
    elif step in AMOUNTS:
        template = texts.BUDGET_OPTION if step == "budget" else texts.AREA_OPTION
        rows = _rows([_button(template.format(v), f"v:{step}:{v}") for v in AMOUNTS[step]])
        rows.append([_button(texts.NO_LIMIT, f"v:{step}:0")])
        return InlineKeyboardMarkup(rows)
    rows.append([_button(texts.SKIP if step == "home" else texts.NEXT, f"n:{step}")])
    return InlineKeyboardMarkup(rows)


async def _show(update: Update, context: ContextTypes.DEFAULT_TYPE, step: str) -> None:
    context.user_data["step"] = step
    draft = context.user_data["draft"]
    await update.effective_chat.send_message(texts.QUESTIONS[step],
                                             reply_markup=keyboard(step, draft))


async def _advance(update: Update, context: ContextTypes.DEFAULT_TYPE, step: str) -> None:
    index = STEPS.index(step) + 1
    if index < len(STEPS):
        await _show(update, context, STEPS[index])
    else:
        await _finish(update, context)


async def _finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db, chat_id = _db(context), update.effective_chat.id
    profile = context.user_data.pop("draft")
    context.user_data.pop("step", None)
    db.save_profile(chat_id, profile)
    await update.effective_chat.send_message(profile_summary(profile, db.towns()))
    found = matches(db, profile)
    # Everything that already matches is available through /list; alerts are for what is new.
    for tender, _ in found:
        db.mark_sent(chat_id, tender.id, "new")
    if not db.active_tenders():
        await update.effective_chat.send_message(texts.NO_DATA_YET)
    elif not found:
        await update.effective_chat.send_message(texts.NO_MATCHES)
    else:
        await update.effective_chat.send_message(texts.FOUND.format(len(found)))
        await _send_page(update, context, 0)


async def _send_page(update: Update, context: ContextTypes.DEFAULT_TYPE, offset: int) -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    found = matches(db, profile)
    if not found:
        await update.effective_chat.send_message(texts.NO_MATCHES)
        return
    for tender, result in found[offset:offset + LIST_PAGE]:
        await update.effective_chat.send_message(tender_card(tender, result))
    left = len(found) - offset - LIST_PAGE
    if left > 0:
        await update.effective_chat.send_message(
            texts.MORE_LEFT.format(left),
            reply_markup=InlineKeyboardMarkup([[_button(texts.MORE, f"l:{offset + LIST_PAGE}")]]))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(
        texts.WELCOME,
        reply_markup=InlineKeyboardMarkup([[_button(texts.BEGIN, "w:begin")]]))


async def show_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    profile = db.profile(update.effective_chat.id)
    if not profile:
        await update.effective_chat.send_message(texts.NEED_PROFILE)
        return
    await update.effective_chat.send_message(
        profile_summary(profile, db.towns()),
        reply_markup=InlineKeyboardMarkup([[_button(texts.EDIT, "w:begin")]]))


async def list_matches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_page(update, context, 0)


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(
        texts.STOP_CONFIRM,
        reply_markup=InlineKeyboardMarkup(
            [[_button(texts.STOP_YES, "s:yes"), _button(texts.STOP_NO, "s:no")]]))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_message(texts.HELP)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action, _, rest = query.data.partition(":")

    if action == "w":
        saved = _db(context).profile(update.effective_chat.id)
        context.user_data["draft"] = saved or Profile()
        await _show(update, context, STEPS[0])
    elif action == "l":
        await _send_page(update, context, int(rest))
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
        elif action == "n":
            await _advance(update, context, step)
        elif action == "v":
            setattr(draft, "budget" if step == "budget" else "min_area", int(value) or None)
            await _advance(update, context, step)
        elif action == "t":
            if step == "about":
                setattr(draft, value, not getattr(draft, value))
            else:
                chosen = draft.regions if step == "places" else getattr(draft, step)
                code = int(value)
                chosen.remove(code) if code in chosen else chosen.append(code)
            await query.edit_message_reply_markup(keyboard(step, draft))
        elif action == "h":
            draft.home_town = int(value)
            await _advance(update, context, step)
        elif action == "a":
            if int(value) not in draft.towns:
                draft.towns.append(int(value))
            await update.effective_chat.send_message(
                texts.TOWN_ADDED, reply_markup=keyboard(step, draft))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Free text is only used to search for a town, in the two steps that ask for one."""
    step = context.user_data.get("step")
    if step not in ("home", "places"):
        await update.effective_chat.send_message(texts.HELP)
        return
    wanted = update.effective_message.text.strip()
    towns = _db(context).towns()
    hits = sorted((name != wanted, not name.startswith(wanted), name, code)
                  for code, name in towns.items() if len(wanted) >= 2 and wanted in name)[:8]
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
        collect(RamiClient(), db)
    finally:
        db.close()


async def deliver(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    for chat_id, profile, cursor in db.users():
        latest = db.last_change_id()
        try:
            for message in plan(db, chat_id, profile, cursor):
                await context.bot.send_message(chat_id, message.text)
                for tender_id, kind in message.marks:
                    db.mark_sent(chat_id, tender_id, kind)
            db.set_change_cursor(chat_id, latest)
        except Forbidden:  # the user blocked the bot
            db.delete_user(chat_id)
        except TelegramError as error:
            log.warning("delivery failed: %s", type(error).__name__)


async def daily(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await asyncio.to_thread(refresh, context.application.bot_data["db_path"])
    except Exception:
        log.exception("collection failed, nothing sent")
        return
    await deliver(context)


def build_app(token: str, db_path: Path) -> Application:
    app = (ApplicationBuilder().token(token)
           .defaults(Defaults(parse_mode=ParseMode.HTML,
                              link_preview_options=LinkPreviewOptions(is_disabled=True)))
           .build())
    app.bot_data.update(db=Database(db_path), db_path=db_path)
    private = filters.ChatType.PRIVATE
    for name, handler in (("start", start), ("profile", show_profile), ("list", list_matches),
                          ("stop", stop), ("help", help_command)):
        app.add_handler(CommandHandler(name, handler, filters=private))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_daily(daily, time(hour=8, tzinfo=TZ))
    if not app.bot_data["db"].active_tenders():
        app.job_queue.run_once(daily, when=1)
    return app
