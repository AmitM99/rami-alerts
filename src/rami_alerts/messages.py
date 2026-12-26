"""Message templates (Telegram HTML). All user facing text of alerts lives here."""

from __future__ import annotations

from datetime import datetime
from html import escape

from . import codes
from .extras import HISTORY_FROM_YEAR
from .match import Match
from .models import TZ, Profile, Tender, parse_date

SOURCE_LINE = "מקור: רשות מקרקעי ישראל · הפרטים המחייבים בחוברת המכרז"
LOTTERY_LIST = "https://www.dira.moch.gov.il/#/ProjectsList"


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
    if tender.is_open(now):
        lines.append("🟢 <b>פתוח להגשה</b>")
    else:
        lines.append(f"🟡 <b>עוד לא נפתח</b> · ההגשה מתחילה ב-{_date(tender.opens)}")
    lines.append("📄 חוברת המכרז פורסמה" if tender.has_booklet else "📭 עוד אין חוברת מכרז")
    if tender.published:
        lines.append(f"🗓 פורסם: {_date(tender.published)}")
    lines.append(f"⏳ סגירה: {_date(tender.closes)}{_days_left(tender.closes, now)}")
    if tender.units:
        lines.append(f"🏠 יחידות דיור: {tender.units:,}")
    if tender.cheapest_cost is not None:
        label = "קרקע ופיתוח" if tender.kind == 2 else "מחיר סף ופיתוח"
        lines.append(f"💰 {label}: מ-{tender.cheapest_cost:,.0f} ₪")
    if result.reasons or result.warnings:
        lines.append("\n<b>למה זה כנראה מתאים לך</b>")
        lines += [f"✅ {escape(r)}" for r in result.reasons]
        lines += [f"⚠️ {escape(w)}" for w in result.warnings]
    lines.append(f'\n<a href="{tender.url}">לדף המכרז {escape(tender.name)}</a>')
    lines.append(f"<i>{SOURCE_LINE}</i>")
    return "\n".join(lines)


def _line(tender: Tender, note: str) -> str:
    return f'• <a href="{tender.url}">{escape(tender.place)}</a> · {escape(note)}'


def digest(title: str, items: list[tuple[Tender, str]]) -> str:
    lines = [f"<b>{escape(title)}</b>", ""]
    lines += [_line(tender, note) for tender, note in items]
    lines.append(f"\n<i>{SOURCE_LINE}</i>")
    return "\n".join(lines)


def short_note(tender: Tender, now: datetime | None = None) -> str:
    dot = "🟢" if tender.is_open(now or datetime.now(TZ)) else "🟡"
    booklet = " 📄" if tender.has_booklet else ""
    return f"{dot} {_title(tender)}, סגירה {_date(tender.closes)}{booklet}"


def offer_line(offer: dict) -> str:
    parts = [offer["town"]]
    if offer.get("units"):
        parts.append(f"{offer['units']:,} דירות")
    if offer.get("price_per_meter"):
        parts.append(f"{offer['price_per_meter']:,.0f} ₪ למ\"ר")
    if offer.get("builder"):
        parts.append(offer["builder"])
    text = escape(" · ".join(parts))
    link = offer.get("link")
    return f'• <a href="{escape(link)}">{text}</a>' if link else f"• {text}"


def offers_message(offers: list[dict]) -> str:
    return "\n".join(["<b>🏢 דירה בהנחה: דירות ללא הגרלה</b>", "", *map(offer_line, offers),
                      "\n<i>מקור: משרד הבינוי והשיכון, data.gov.il · נדרשת זכאות</i>"])


def news_message(news: list[dict]) -> str:
    """Headlines only. The link goes to the official lottery list: a single lottery cannot be
    linked, because its id exists only on the site that forbids automated reading."""
    lines = [f'• {escape(n["title"])} ({escape(n["source"])})' for n in news]
    return "\n".join(["<b>📰 פרסומים על דירה בהנחה</b>", "", *lines,
                      f'\n<a href="{LOTTERY_LIST}">👉 להגרלות באתר הרשמי</a>'])


def odds_message(stats: dict) -> str:
    year, month = stats["until"].split("-")
    ratio = stats["subscribers"] / stats["units"]
    return "\n".join([
        f"<b>🎲 {escape(stats['town'])}: הגרלות עבר</b>",
        f"מ-{HISTORY_FROM_YEAR} עד {month}.{year}",
        "",
        f"הגרלות: {stats['lotteries']:,}",
        f"דירות: {stats['units']:,}",
        f"נרשמים (בסך כל ההגרלות): {stats['subscribers']:,}",
        f"בממוצע כ-{ratio:,.0f} נרשמים על כל דירה",
        "",
        "<i>זה ממוצע היסטורי ולא הסיכוי האישי: למילואימניקים ולבני מקום יש מכסות נפרדות.\n"
        "מקור: משרד הבינוי והשיכון, data.gov.il</i>",
    ])


def change_note(field: str, old: object, new: object) -> str:
    if field == "closes":
        return f"מועד הסגירה זז מ-{_date(old)} ל-{_date(new)}"
    if field == "booklet_published":
        return "📄 פורסמה חוברת מכרז"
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
            (profile.combat_reservist, "שירות לוחם"),
            (profile.homeless, "ללא דירה"),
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
        ("ייעוד", ", ".join(codes.PURPOSE_GROUPS[p][0] for p in profile.purposes
                             if p in codes.PURPOSE_GROUPS) or "הכול"),
        ("סוגי מכרז", ", ".join(codes.KINDS[k] for k in profile.kinds) or "הכול"),
        ("תקציב", f"עד {profile.budget:,} ₪" if profile.budget else "בלי הגבלה"),
        ("שטח מגרש", f"מ-{profile.min_area:,} מ\"ר" if profile.min_area else "בלי הגבלה"),
        ("דירה בהנחה", "כן" if profile.apartments else "לא"),
    ]
    return "<b>הפרופיל שלך</b>\n" + "\n".join(f"{k}: {escape(v)}" for k, v in rows)
