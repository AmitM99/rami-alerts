"""Daily collection run: search, tag populations, fetch details, record changes."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime

import httpx

from .db import Database
from .extras import town_key
from .models import TZ, Tender, parse_date
from .rami import RamiClient, parse_row, with_details

log = logging.getLogger(__name__)

# Besides new and edited tenders, re-read this many of the oldest detail pages per run.
ROTATION = 60


class SuspiciousResult(RuntimeError):
    """The source returned far fewer tenders than we know about."""


@dataclass
class Summary:
    seen: int = 0
    new: int = 0
    changes: int = 0
    closed: int = 0
    errors: int = 0


def _check_tags(tags: dict[int, set[int]], rows: list[dict], previous: list[Tender]) -> None:
    """A broken population filter would silently change who sees what."""
    tagged_before = sum(1 for t in previous if t.populations)
    if tagged_before >= 20 and len(tags) < tagged_before / 2:
        raise SuspiciousResult(f"{len(tags)} tagged tenders, {tagged_before} before")
    if len(rows) >= 20 and sum(1 for codes_ in tags.values() if len(codes_) > 10) > len(rows) / 2:
        raise SuspiciousResult("population filter seems to be ignored")


def collect(client: RamiClient, db: Database, rotation: int = ROTATION) -> Summary:
    rows = [row for row in client.search() if isinstance(row, dict) and row.get("MichrazID")]
    previous = db.active_tenders()
    now = datetime.now(TZ)
    # Tenders that already closed are expected to vanish.
    still_open = [t for t in previous if not t.closes or parse_date(t.closes) > now]
    if not rows or len(rows) < len(still_open) / 2:
        raise SuspiciousResult(f"search returned {len(rows)} tenders, {len(still_open)} known")

    towns = client.towns()
    db.save_towns(towns)
    db.set_meta("town_regions", {town_key(towns[r["KodYeshuv"]]): r.get("KodMerchav")
                                 for r in rows if r.get("KodYeshuv") in towns})
    tags = client.population_map()
    _check_tags(tags, rows, previous)
    to_refresh = set(db.stale_details(rotation)) | db.missing_details()

    summary = Summary(seen=len(rows))
    for row in rows:
        try:
            _store(client, db, row, towns, tags, to_refresh, summary)
        except Exception:  # one bad record must not stop the rest
            summary.errors += 1
            log.exception("failed to process tender %s", row["MichrazID"])

    summary.closed = db.deactivate_except({row["MichrazID"] for row in rows})
    db.mark_collected()
    log.info("collected %s", summary)
    return summary


def _store(client: RamiClient, db: Database, row: dict, towns: dict[int, str],
           tags: dict[int, set[int]], to_refresh: set[int], summary: Summary) -> None:
    tender = parse_row(row, towns, tags.get(row["MichrazID"], set()))
    old = db.tender(tender.id)
    had_details = old is not None and db.has_details(tender.id)
    if old:
        tender = replace(tender, lots=old.lots)
    edited = old is not None and (
        (old.closes, old.booklet_updated, old.opens, old.has_booklet)
        != (tender.closes, tender.booklet_updated, tender.opens, tender.has_booklet)
    )
    fetched = failed = False
    if old is None or edited or tender.id in to_refresh:
        try:
            tender = with_details(tender, client.details(tender.id))
            fetched = True
        except (httpx.HTTPError, ValueError) as error:
            failed = True
            summary.errors += 1
            log.warning("details failed for %s: %s", tender.id, type(error).__name__)

    changes = []
    if old:
        if old.closes != tender.closes:
            changes.append(("closes", old.closes, tender.closes))
        if tender.has_booklet and not old.has_booklet:
            changes.append(("booklet_published", False, True))
        elif old.booklet_updated != tender.booklet_updated:
            changes.append(("booklet", old.booklet_updated, tender.booklet_updated))
        # Before the first successful detail fetch there is no price to compare with.
        if had_details and fetched and old.cheapest_cost != tender.cheapest_cost:
            changes.append(("price", old.cheapest_cost, tender.cheapest_cost))
    else:
        summary.new += 1
    summary.changes += len(changes)
    db.save_tender(tender, details_fetched=fetched, changes=tuple(changes),
                   details_stale=failed)
