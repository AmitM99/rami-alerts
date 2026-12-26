"""Daily collection run: search, tag populations, fetch details, record changes."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

import httpx

from .db import Database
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
    detail_errors: int = 0


def collect(client: RamiClient, db: Database, rotation: int = ROTATION) -> Summary:
    rows = client.search()
    known = len(db.active_tenders())
    if not rows or len(rows) < known / 2:
        raise SuspiciousResult(f"search returned {len(rows)} tenders, {known} known")

    towns = client.towns()
    db.save_towns(towns)
    tags = client.population_map()
    to_refresh = set(db.stale_details(rotation)) | db.missing_details()

    summary = Summary(seen=len(rows))
    for row in rows:
        tender = parse_row(row, towns, tags.get(row["MichrazID"], set()))
        old = db.tender(tender.id)
        if old:
            tender = replace(tender, lots=old.lots)
        edited = old is not None and (
            (old.closes, old.booklet_updated, old.opens)
            != (tender.closes, tender.booklet_updated, tender.opens)
        )
        fetched = False
        if old is None or edited or tender.id in to_refresh:
            try:
                tender = with_details(tender, client.details(tender.id))
                fetched = True
            except (httpx.HTTPError, ValueError) as error:
                summary.detail_errors += 1
                log.warning("details failed for %s: %s", tender.id, type(error).__name__)
        if old is None:
            summary.new += 1
        else:
            if old.closes != tender.closes:
                db.add_change(tender.id, "closes", old.closes, tender.closes)
                summary.changes += 1
            if old.booklet_updated != tender.booklet_updated:
                db.add_change(tender.id, "booklet", old.booklet_updated, tender.booklet_updated)
                summary.changes += 1
            # Lots are empty before the first successful detail fetch: not a price change.
            if old.lots and old.cheapest_cost != tender.cheapest_cost:
                db.add_change(tender.id, "price", old.cheapest_cost, tender.cheapest_cost)
                summary.changes += 1
        db.save_tender(tender, details_fetched=fetched)

    summary.closed = db.deactivate_except({row["MichrazID"] for row in rows})
    log.info("collected %s", summary)
    return summary
