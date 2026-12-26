"""Pure matching: (profile, tender) -> verdict with human readable reasons.

The source only tags populations on some tenders, and the tender booklet is what
binds. So a missing tag means "unknown", and nothing here ever says "eligible".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from . import codes
from .models import TZ, Lot, Profile, Tender, parse_date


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
    if profile.purposes and codes.purpose_group(tender.purpose) not in profile.purposes:
        return Match(False)

    result = Match(True)
    if not (_match_place(profile, tender, result)
            and _match_populations(profile, tender, result)
            and _match_lots(profile, tender, result)):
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
        if profile.home_town is not None and tags & _council_tags(profile):
            result.warnings.append("יש עדיפות לתושבי מועצה אזורית, כדאי לבדוק אם זו המועצה הרלוונטית")
            return True
        return False

    result.reasons.extend(found)
    result.priority = bool(found)
    if not found:
        result.reasons.append("פתוח גם לכלל הציבור")
    if codes.HOMELESS in tags and not open_to_all and not profile.homeless:
        result.warnings.append("מתויג גם לחסרי דיור, כדאי לבדוק בחוברת אם זה תנאי")
    return True


def _council_tags(profile: Profile) -> set[int]:
    """Council-level local tags the user could belong to."""
    wanted = {15}
    if profile.combat_reservist:
        wanted.add(10)
    if profile.active_reservist:
        wanted.add(12)
    return wanted


def _match_lots(profile: Profile, tender: Tender, result: Match) -> bool:
    """Budget and plot size must hold for the same lot. Unpublished values cannot rule it out."""
    if profile.budget is None and profile.min_area is None:
        return True
    lots = tender.lots or (Lot(),)
    fitting = [
        lot for lot in lots
        if (profile.budget is None or lot.total_cost is None or lot.total_cost <= profile.budget)
        and (profile.min_area is None or lot.area is None or lot.area >= profile.min_area)
    ]
    if not fitting:
        return False
    if profile.budget is not None:
        costs = [lot.total_cost for lot in fitting if lot.total_cost is not None]
        if costs:
            result.reasons.append("המחיר בפרסום בתוך התקציב שלך")
        else:
            result.warnings.append("לא פורסם מחיר, אי אפשר לבדוק תקציב")
    if profile.min_area is not None:
        if any(lot.area is not None for lot in fitting):
            result.reasons.append(f"יש מגרש של {profile.min_area:,} מ\"ר ומעלה")
        else:
            result.warnings.append("לא פורסם שטח מגרש")
    return True
