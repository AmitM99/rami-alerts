"""Decide what each user should receive. No Telegram calls here."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from .db import Database
from .match import Match, match
from .messages import change_note, digest, short_note, tender_card
from .models import TZ, Profile, Tender, parse_date

CARD_LIMIT = 5
REMIND_DAYS = 3


@dataclass
class Outgoing:
    text: str
    marks: list[tuple[int, str]] = field(default_factory=list)  # (tender id, kind)


def matches(db: Database, profile: Profile, now: datetime | None = None) -> list[tuple[Tender, Match]]:
    """Matching tenders: priority groups first, then by closing date."""
    now = now or datetime.now(TZ)
    found = [(t, m) for t in db.active_tenders() if (m := match(profile, t, now)).matched]
    far = datetime.max.replace(tzinfo=TZ)
    return sorted(found, key=lambda p: (not p[1].priority, parse_date(p[0].closes) or far))


def plan(db: Database, chat_id: int, profile: Profile, cursor: int,
         now: datetime | None = None) -> list[Outgoing]:
    now = now or datetime.now(TZ)
    found = matches(db, profile, now)
    out: list[Outgoing] = []

    fresh = [(t, m) for t, m in found if not db.was_sent(chat_id, t.id, "new")]
    for tender, result in fresh[:CARD_LIMIT]:
        out.append(Outgoing(tender_card(tender, result, now), [(tender.id, "new")]))
    rest = fresh[CARD_LIMIT:]
    if rest:
        items = [(t, short_note(t)) for t, _ in rest]
        out.append(Outgoing(digest(f"עוד {len(rest)} מכרזים חדשים", items),
                            [(t.id, "new") for t, _ in rest]))

    known = {t.id: t for t, _ in found if db.was_sent(chat_id, t.id, "new")}

    changed = [
        (known[row["tender_id"]],
         change_note(row["field"], json.loads(row["old"]), json.loads(row["new"])))
        for row in db.changes_after(cursor)
        if row["tender_id"] in known
    ]
    if changed:
        out.append(Outgoing(digest("🔄 שינויים במכרזים שקיבלת", changed)))

    closing, marks = [], []
    for tender in known.values():
        closes = parse_date(tender.closes)
        if not closes or (closes - now).days >= REMIND_DAYS:
            continue
        kind = f"closing:{tender.closes}"  # a postponed tender gets a new reminder
        if not db.was_sent(chat_id, tender.id, kind):
            closing.append((tender, short_note(tender)))
            marks.append((tender.id, kind))
    if closing:
        out.append(Outgoing(digest("⏰ נסגרים בימים הקרובים", closing), marks))
    return out
