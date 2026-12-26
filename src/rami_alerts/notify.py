"""Decide what each user should receive. No Telegram calls here."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from .db import Database
from .extras import town_key
from .match import Match, match
from .messages import (change_note, digest, news_message, offers_message, short_note,
                       tender_card)
from .models import TZ, Profile, Tender, parse_date

CARD_LIMIT = 5
REMIND_DAYS = 3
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
        marks = [(t.id, kind or f"closing:{t.closes}") for t, _ in chunk] if kind != "" else []
        out.append(Outgoing(digest(title, chunk), marks))
    return out


def matches(db: Database, profile: Profile, now: datetime | None = None) -> list[tuple[Tender, Match]]:
    """Matching tenders: priority groups first, then by closing date."""
    now = now or datetime.now(TZ)
    found = [(t, m) for t in db.active_tenders() if (m := match(profile, t, now)).matched]
    far = datetime.max.replace(tzinfo=TZ)
    # What can be applied for today comes first.
    return sorted(found, key=lambda p: (not p[0].is_open(now), not p[1].priority,
                                        parse_date(p[0].closes) or far))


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


def plan(db: Database, chat_id: int, profile: Profile, cursor: int,
         now: datetime | None = None, latest: int | None = None) -> list[Outgoing]:
    now = now or datetime.now(TZ)
    found = matches(db, profile, now)
    out: list[Outgoing] = []

    fresh = [(t, m) for t, m in found if not db.was_sent(chat_id, t.id, "new")]
    for tender, result in fresh[:CARD_LIMIT]:
        out.append(Outgoing(tender_card(tender, result, now), new_marks(tender, now)))
    rest = fresh[CARD_LIMIT:]
    more = _digests(f"עוד {len(rest)} מכרזים חדשים",
                    [(t, short_note(t, now)) for t, _ in rest], "new")
    later = {t.id for t, _ in rest if not t.is_open(now)}
    for message in more:
        message.marks += [(i, "awaiting") for i, _ in message.marks if i in later]
    out += more

    known = {t.id: t for t, _ in found if db.was_sent(chat_id, t.id, "new")}

    changed = [
        (known[row["tender_id"]],
         change_note(row["field"], json.loads(row["old"]), json.loads(row["new"])))
        for row in db.changes_after(cursor)
        if row["tender_id"] in known and (latest is None or row["id"] <= latest)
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
    out += _digests("🟢 נפתחה ההגשה", opened, "opened")

    closing = []
    for tender in known.values():
        closes = parse_date(tender.closes)
        if not closes or (closes - now).days >= REMIND_DAYS:
            continue
        # A postponed tender gets a new reminder, because the kind includes the date.
        if not db.was_sent(chat_id, tender.id, f"closing:{tender.closes}"):
            closing.append((tender, short_note(tender, now)))
    out += _digests("⏰ נסגרים בימים הקרובים", closing)
    out += _extras(db, chat_id, profile)
    return out
