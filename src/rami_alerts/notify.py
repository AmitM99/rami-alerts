"""Decide what each user should receive. No Telegram calls here."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime

from .db import Database
from .extras import town_key
from .match import Match, match
from .messages import (change_note, digest, news_message, offers_message, short_note,
                       tender_card)
from .models import REMINDER_DAYS, TZ, Profile, Tender, parse_date

CARD_LIMIT = 5
CLOSING_SOON_DAYS = 14
RECENT_DAYS = 30
VIEWS = ("all", "open", "soon", "booklet", "nobooklet", "recent")
DIGEST_SIZE = 10


@dataclass
class Outgoing:
    text: str
    marks: list[tuple[int, str]] = field(default_factory=list)  # (tender id, kind)
    cursor: int | None = None  # change cursor to store once this message is sent
    items: list[str] = field(default_factory=list)  # ids of apartment offers and news


def _digests(title: str, items: list[tuple[Tender, str]], kind: str | None = None) -> list[Outgoing]:
    """Split a long list over several messages, so nothing is marked without being shown."""
    out = []
    for start in range(0, len(items), DIGEST_SIZE):
        chunk = items[start:start + DIGEST_SIZE]
        marks = [(t.id, kind) for t, _ in chunk] if kind else []
        out.append(Outgoing(digest(title, chunk), marks))
    return out


def matches(db: Database, profile: Profile, now: datetime | None = None) -> list[tuple[Tender, Match]]:
    """Matching tenders: priority groups first, then by closing date."""
    now = now or datetime.now(TZ)
    found = [(t, m) for t in db.active_tenders() if (m := match(profile, t, now)).matched
             and (t.is_open(now) or not profile.only_open)
             and (t.has_booklet or not profile.only_booklet)]
    far = datetime.max.replace(tzinfo=TZ)
    # What can be applied for today comes first.
    return sorted(found, key=lambda p: (not p[0].is_open(now), not p[1].priority,
                                        parse_date(p[0].closes) or far))


def view(found: list[tuple[Tender, Match]], name: str,
         now: datetime | None = None) -> list[tuple[Tender, Match]]:
    """One of the ready made lists over the matching tenders."""
    now = now or datetime.now(TZ)
    if name == "open":
        return [p for p in found if p[0].is_open(now)]
    if name == "booklet":
        return [p for p in found if p[0].has_booklet]
    if name == "nobooklet":
        return [p for p in found if not p[0].has_booklet]
    if name == "soon":
        soon = [p for p in found if p[0].closes
                and (parse_date(p[0].closes) - now).days < CLOSING_SOON_DAYS]
        return sorted(soon, key=lambda p: parse_date(p[0].closes))
    if name == "recent":
        recent = [p for p in found if p[0].published
                  and (now - parse_date(p[0].published)).days < RECENT_DAYS]
        return sorted(recent, key=lambda p: parse_date(p[0].published), reverse=True)
    return found


def new_marks(tender: Tender, now: datetime) -> list[tuple[int, str]]:
    """What to record once a tender was shown. "awaiting" asks for a note when it opens."""
    marks = [(tender.id, "new")]
    if not tender.is_open(now):
        marks.append((tender.id, "awaiting"))
    return marks


def offers(db: Database, profile: Profile) -> list[dict]:
    """Apartment offers in the places the user chose (all of them if none were chosen)."""
    found = db.items("offer")
    if not profile.regions and not profile.towns:
        return found
    towns = db.towns()
    chosen = {town_key(towns[c]) for c in profile.towns if c in towns}
    regions = db.get_meta("town_regions", {})
    return [o for o in found if town_key(o["town"]) in chosen
            or regions.get(town_key(o["town"])) in profile.regions]


def _extras(db: Database, chat_id: int, profile: Profile) -> list[Outgoing]:
    if not profile.apartments:
        return []
    out = []
    for found, render in ((offers(db, profile), offers_message),
                          (db.items("news"), news_message)):
        fresh = [i for i in found if not db.item_was_sent(chat_id, i["id"])]
        for start in range(0, len(fresh), DIGEST_SIZE):
            chunk = fresh[start:start + DIGEST_SIZE]
            out.append(Outgoing(render(chunk), items=[i["id"] for i in chunk]))
    return out


def _reminded(db: Database, chat_id: int, tender: Tender, days: int) -> bool:
    """Whether a reminder at this distance or closer already went out for this closing date."""
    kinds = [f"closing:{d}:{tender.closes}" for d in REMINDER_DAYS if d <= days]
    if days >= 3:
        kinds.append(f"closing:{tender.closes}")  # written before distances were configurable
    return any(db.was_sent(chat_id, tender.id, kind) for kind in kinds)


def plan(db: Database, chat_id: int, profile: Profile, cursor: int,
         now: datetime | None = None, latest: int | None = None) -> list[Outgoing]:
    now = now or datetime.now(TZ)
    found = matches(db, profile, now)
    out: list[Outgoing] = []

    def skip(tender_id: int, kind: str) -> None:
        """The user turned this event off: remember it, so turning it on does not replay it."""
        db.mark_sent(chat_id, tender_id, kind)

    if profile.only_open and "opened" in profile.events:
        # Hidden until they open, but remember them so the opening is announced.
        for tender, _ in matches(db, replace(profile, only_open=False), now):
            if not tender.is_open(now):
                db.mark_sent(chat_id, tender.id, "awaiting")

    fresh = [(t, m) for t, m in found if not db.was_sent(chat_id, t.id, "new")]
    if "new" not in profile.events:
        for tender, _ in fresh:
            for tender_id, kind in new_marks(tender, now):
                skip(tender_id, kind)
        fresh = []
    for tender, result in fresh[:CARD_LIMIT]:
        marks = new_marks(tender, now)
        if tender.is_open(now) and db.was_sent(chat_id, tender.id, "awaiting"):
            marks.append((tender.id, "opened"))  # this card already says it is open
        out.append(Outgoing(tender_card(tender, result, now), marks))
    rest = fresh[CARD_LIMIT:]
    more = _digests(f"עוד {len(rest)} מכרזים חדשים",
                    [(t, short_note(t, now)) for t, _ in rest], "new")
    later = {t.id for t, _ in rest if not t.is_open(now)}
    just_opened = {t.id for t, _ in rest
                   if t.is_open(now) and db.was_sent(chat_id, t.id, "awaiting")}
    for message in more:
        message.marks += [(i, "opened") for i, _ in message.marks if i in just_opened]
        message.marks += [(i, "awaiting") for i, _ in message.marks if i in later]
    out += more

    known = {t.id: t for t, _ in found if db.was_sent(chat_id, t.id, "new")}

    changed = [
        (known[row["tender_id"]],
         change_note(row["field"], json.loads(row["old"]), json.loads(row["new"])))
        for row in db.changes_after(cursor)
        if row["tender_id"] in known and (latest is None or row["id"] <= latest)
        and ("booklet" if row["field"].startswith("booklet") else "changes") in profile.events
    ]
    if changed:
        messages = _digests("🔄 שינויים במכרזים שקיבלת", changed, "")
        messages[-1].cursor = latest
        out += messages

    opened = [
        (t, short_note(t, now)) for t in known.values()
        if t.is_open(now) and db.was_sent(chat_id, t.id, "awaiting")
        and not db.was_sent(chat_id, t.id, "opened")
    ]
    if "opened" in profile.events:
        out += _digests("🟢 נפתחה ההגשה", opened, "opened")
    else:
        for tender, _ in opened:
            skip(tender.id, "opened")

    # One reminder per chosen distance. The kind includes the date, so a postponement reminds again.
    closing: dict[str, list[tuple[Tender, str]]] = {}
    for tender in known.values():
        closes = parse_date(tender.closes)
        if not closes:
            continue
        # Calendar days, so the answer is the same at every delivery hour of a day.
        left = (closes.astimezone(TZ).date() - now.astimezone(TZ).date()).days
        due = [days for days in profile.reminders if left <= days]
        kind = f"closing:{min(due)}:{tender.closes}" if due else ""
        if due and not _reminded(db, chat_id, tender, min(due)):
            closing.setdefault(kind, []).append((tender, short_note(tender, now)))
    pairs = [(kind, item) for kind, items in closing.items() for item in items]
    pairs.sort(key=lambda pair: parse_date(pair[1][0].closes))
    for start in range(0, len(pairs), DIGEST_SIZE):
        chunk = pairs[start:start + DIGEST_SIZE]
        out.append(Outgoing(digest("⏰ נסגרים בקרוב", [item for _, item in chunk]),
                            [(item[0].id, kind) for kind, item in chunk]))
    out += _extras(db, chat_id, profile)
    return out
