"""Pure matching: (profile, tender) -> verdict with human readable reasons.

The source only tags populations on some tenders, and the tender booklet is what
binds. So a missing tag means "unknown", and nothing here ever says "eligible".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from . import codes
from .models import TZ, Profile, Tender, parse_date


@dataclass
class Match:
    matched: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    priority: bool = False  # the tender is tagged for a group the user belongs to


def match(profile: Profile, tender: Tender, now: datetime | None = None) -> Match:
    now = now or datetime.now(TZ)
    closes = parse_date(tender.closes)
    if closes and closes <= now:
        return Match(False)
    if profile.kinds and tender.kind not in profile.kinds:
        return Match(False)
    if profile.purposes and tender.purpose not in profile.purposes:
        return Match(False)

    result = Match(True)
    if not (_match_place(profile, tender, result)
            and _match_populations(profile, tender, result)
            and _match_budget(profile, tender, result)
            and _match_area(profile, tender, result)):
        return Match(False)
    return result


def _match_place(profile: Profile, tender: Tender, result: Match) -> bool:
    if not profile.regions and not profile.towns:
        return True
    if tender.town_code in profile.towns:
        result.reasons.append(f"ביישוב שבחרת: {tender.town}")
        return True
    if tender.region in profile.regions:
        result.reasons.append(f"באזור שבחרת: {codes.REGIONS.get(tender.region, '')}")
        return True
    return False


def _match_populations(profile: Profile, tender: Tender, result: Match) -> bool:
    tags = set(tender.populations)
    if not tags:
        result.warnings.append("לא צוינה אוכלוסיית יעד, צריך לבדוק בחוברת")
        return True

    local = profile.home_town is not None and profile.home_town == tender.town_code
    found: list[str] = []
    if profile.reservist or profile.active_reservist or profile.combat_reservist:
        if tags & codes.RESERVE_ANY:
            found.append("יש במכרז הקצאה למילואימניקים")
    if profile.combat_reservist and tags & codes.RESERVE_COMBAT:
        found.append("יש הקצאה ללוחמי מילואים")
    if local and profile.combat_reservist and tags & codes.RESERVE_COMBAT_LOCAL:
        found.append("יש הקצאה ללוחמי מילואים בני מקום")
    if local and profile.active_reservist and tags & codes.RESERVE_ACTIVE_LOCAL:
        found.append("יש הקצאה למילואימניקים פעילים בני מקום")
    if profile.homeless and codes.HOMELESS in tags:
        found.append("מתויג לחסרי דיור")
    if profile.disability and codes.DISABILITY in tags:
        found.append("מתויג לאנשים עם מוגבלות")
    if profile.minority_security and codes.MINORITY_SECURITY in tags:
        found.append("מתויג לבני מיעוטים מומלצי כוחות הביטחון")
    if local and tags & codes.LOCALS:
        found.append("יש עדיפות לבני מקום ביישוב שלך")

    open_to_all = codes.GENERAL_PUBLIC in tags
    if not found and not open_to_all:
        # Council membership cannot be derived from the town, so do not rule it out.
        if profile.home_town is not None and tags & codes.COUNCIL_LEVEL:
            result.warnings.append("יש עדיפות לתושבי מועצה אזורית, בדוק אם זו שלך")
            return True
        return False

    result.reasons.extend(found)
    result.priority = bool(found)
    if not found:
        result.reasons.append("פתוח גם לכלל הציבור")
    if codes.HOMELESS in tags and not open_to_all and not profile.homeless:
        result.warnings.append("מתויג גם לחסרי דיור, בדוק בחוברת אם זה תנאי")
    return True


def _match_budget(profile: Profile, tender: Tender, result: Match) -> bool:
    if profile.budget is None:
        return True
    cheapest = tender.cheapest_cost
    if cheapest is None:
        result.warnings.append("לא פורסם מחיר, אי אפשר לבדוק תקציב")
        return True
    if cheapest > profile.budget:
        # A lot without a published price might still fit.
        if any(lot.total_cost is None for lot in tender.lots):
            result.warnings.append("חלק מהמגרשים מעל התקציב, לאחרים אין מחיר")
            return True
        return False
    result.reasons.append(f"מחיר סף ופיתוח מ-{cheapest:,.0f} ₪, בתוך התקציב")
    return True


def _match_area(profile: Profile, tender: Tender, result: Match) -> bool:
    if profile.min_area is None:
        return True
    areas = [lot.area for lot in tender.lots if lot.area is not None]
    if not areas:
        result.warnings.append("לא פורסם שטח מגרש")
        return True
    if max(areas) < profile.min_area:
        return False
    result.reasons.append(f"יש מגרש של {profile.min_area:,} מ\"ר ומעלה")
    return True
