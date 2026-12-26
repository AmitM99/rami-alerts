"""Message templates (Telegram HTML). All user facing text of alerts lives here."""

from __future__ import annotations

from datetime import datetime
from html import escape

from . import codes
from .match import Match
from .models import TZ, Profile, Tender, parse_date

SOURCE_LINE = "מקור: רשות מקרקעי ישראל · הפרטים המחייבים בחוברת המכרז"
DIGEST_LIMIT = 10


def _date(value: str | None) -> str:
    parsed = parse_date(value)
    return parsed.astimezone(TZ).strftime("%d.%m.%Y") if parsed else "לא פורסם"


def _days_left(value: str | None, now: datetime) -> str:
    parsed = parse_date(value)
    if not parsed:
        return ""
    days = (parsed.astimezone(TZ).date() - now.astimezone(TZ).date()).days
    if days <= 0:
        return " (היום)"
    return " (מחר)" if days == 1 else f" (עוד {days} ימים)"


def _title(tender: Tender) -> str:
    kind = codes.KINDS.get(tender.kind, "מכרז")
    purpose = codes.PURPOSES.get(tender.purpose)
    return f"{kind} · {purpose}" if purpose else kind


def tender_card(tender: Tender, result: Match, now: datetime | None = None) -> str:
    now = now or datetime.now(TZ)
    lines = [f"🏷 <b>{escape(_title(tender))}</b>", f"📍 <b>{escape(tender.place)}</b>", ""]
    opens = parse_date(tender.opens)
    if opens and opens > now:
        lines.append(f"🟡 ההרשמה נפתחת ב-{_date(tender.opens)}")
    lines.append(f"⏳ סגירה: {_date(tender.closes)}{_days_left(tender.closes, now)}")
    if tender.units:
        lines.append(f"🏠 יחידות דיור: {tender.units:,}")
    if tender.cheapest_cost is not None:
        lines.append(f"💰 מחיר סף ופיתוח: מ-{tender.cheapest_cost:,.0f} ₪")
    if result.reasons or result.warnings:
        lines.append("\n<b>למה זה כנראה מתאים לך</b>")
        lines += [f"✅ {escape(r)}" for r in result.reasons]
        lines += [f"⚠️ {escape(w)}" for w in result.warnings]
    lines.append(f'\n<a href="{tender.url}">לדף המכרז {escape(tender.name)}</a>')
    lines.append(f"<i>{SOURCE_LINE}</i>")
    return "\n".join(lines)


def _line(tender: Tender, note: str) -> str:
    return f'• <a href="{tender.url}">{escape(tender.place)}</a> · {escape(note)}'


def digest(title: str, items: list[tuple[Tender, str]], limit: int = DIGEST_LIMIT) -> str:
    lines = [f"<b>{escape(title)}</b>", ""]
    lines += [_line(tender, note) for tender, note in items[:limit]]
    if len(items) > limit:
        lines.append(f"ועוד {len(items) - limit}. לרשימה המלאה: /list")
    lines.append(f"\n<i>{SOURCE_LINE}</i>")
    return "\n".join(lines)


def short_note(tender: Tender) -> str:
    return f"{_title(tender)}, סגירה {_date(tender.closes)}"


def change_note(field: str, old: object, new: object) -> str:
    if field == "closes":
        return f"מועד הסגירה זז מ-{_date(old)} ל-{_date(new)}"
    if field == "booklet":
        return "חוברת המכרז עודכנה"
    if field == "price" and isinstance(new, (int, float)):
        before = f"מ-{old:,.0f} " if isinstance(old, (int, float)) else ""
        return f"המחיר הנמוך ביותר השתנה {before}ל-{new:,.0f} ₪"
    return "פרטי המכרז עודכנו"


def profile_summary(profile: Profile, towns: dict[int, str]) -> str:
    about = [
        label
        for flag, label in (
            (profile.reservist, "מילואים"),
            (profile.active_reservist, "מילואים פעילים"),
            (profile.combat_reservist, "לוחם מילואים"),
            (profile.homeless, "חסר דיור"),
            (profile.disability, "מוגבלות"),
            (profile.minority_security, "בני מיעוטים מומלצי כוחות הביטחון"),
        )
        if flag
    ]
    places = [codes.REGIONS[r] for r in profile.regions if r in codes.REGIONS]
    places += [towns.get(t, str(t)) for t in profile.towns]
    rows = [
        ("עליי", ", ".join(about) or "לא סומן"),
        ("יישוב מגורים", towns.get(profile.home_town, "לא צוין") if profile.home_town else "לא צוין"),
        ("איפה", ", ".join(places) or "כל הארץ"),
        ("ייעוד", ", ".join(codes.PURPOSES[p] for p in profile.purposes) or "הכול"),
        ("סוגי מכרז", ", ".join(codes.KINDS[k] for k in profile.kinds) or "הכול"),
        ("תקציב", f"עד {profile.budget:,} ₪" if profile.budget else "בלי הגבלה"),
        ("שטח מגרש", f"מ-{profile.min_area:,} מ\"ר" if profile.min_area else "בלי הגבלה"),
    ]
    return "<b>הפרופיל שלך</b>\n" + "\n".join(f"{k}: {escape(v)}" for k, v in rows)
