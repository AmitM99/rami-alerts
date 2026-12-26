"""Apartment information from sources that are meant for automated reading.

- Ministry of Housing datasets on data.gov.il: apartments offered without a lottery,
  and the history of past lotteries.
- Real estate RSS feeds: only the headline and the link, for lottery announcements.

The lottery registration site itself forbids automated collection and is not touched.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import xml.etree.ElementTree as ET
from html import unescape

import httpx

from .db import Database

log = logging.getLogger(__name__)

DATASTORE = "https://data.gov.il/api/3/action/datastore_search"
NO_LOTTERY_RESOURCE = "ea93b3c9-15e2-4b74-a632-097ee53737e4"
HISTORY_RESOURCE = "7c8255d0-49ef-49db-8904-4cf917586031"
HISTORY_FROM_YEAR = 2023

FEEDS = {
    "גלובס": "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=607",
    "ynet": "https://www.ynet.co.il/Integration/StoryRss6.xml",
    "מעריב": "https://www.maariv.co.il/Rss/RssFeedsNadlan",
}
RELEVANT = re.compile(r"דירה בהנחה|מחיר למשתכן|מחיר מטרה|הגרלת ה?דירות|הגרלות ה?דירות")
URL_IN_TITLE = re.compile(r"(?:https?://|www\.|t\.me/)\S+")
TITLE_LIMIT = 200
FEED_LIMIT = 10


def town_key(name: str) -> str:
    """Spelling of town names differs between sources in dashes, quotes and spaces."""
    return re.sub(r"[\s\-–'\"׳״()]", "", name)


def _records(http: httpx.Client, resource: str) -> list[dict]:
    response = http.get(DATASTORE, params={"resource_id": resource, "limit": 10000})
    response.raise_for_status()
    return response.json()["result"]["records"]


def _number(value: object) -> float:
    try:
        number = float(str(value).replace(",", ""))
    except ValueError:
        return 0
    return number if math.isfinite(number) else 0


def parse_offer(row: dict) -> dict | None:
    town = str(row.get("YESHUV") or "").strip()
    if not town:
        return None
    link = str(row.get("LINKTOPROJECTDETAILS") or "").strip()
    identity = f"{town}|{row.get('MISPAR_MITHAM')}|{row.get('MISPAR_HAGRALA')}"
    return {
        "id": f"offer:{identity}",
        "town": town[:60],
        "units": int(_number(row.get("MISPAR_DIROT"))) or None,
        "price_per_meter": _number(row.get("MECHIR_LEMETER")) or None,
        "builder": str(row.get("SHEM_KABLAM") or "").strip()[:80],
        "link": link if link.startswith(("https://", "http://")) else "",
    }


def town_stats(rows: list[dict]) -> dict[str, dict]:
    """Per town totals of lotteries with published results since HISTORY_FROM_YEAR."""
    stats: dict[str, dict] = {}
    last = ""
    for row in rows:
        date = str(row.get("LotteryEndSignupDate") or "")
        match = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", date)
        units = _number(row.get("LotteryHousingUnits"))
        people = _number(row.get("Subscribers"))
        town = str(row.get("LamasName") or "").strip()
        if not (match and town and units and people) or int(match[3]) < HISTORY_FROM_YEAR:
            continue
        last = max(last, f"{match[3]}-{match[2]}")
        entry = stats.setdefault(town_key(town), {"town": town, "lotteries": 0, "units": 0,
                                                  "subscribers": 0})
        entry["lotteries"] += 1
        entry["units"] += int(units)
        entry["subscribers"] += int(people)
    for entry in stats.values():
        entry["until"] = last
    return stats


def parse_feed(source: str, content: bytes) -> list[dict]:
    items = []
    for node in ET.fromstring(content).iter("item"):
        # One line, no links of its own, short: the text comes from outside.
        title = " ".join(unescape(node.findtext("title") or "").split())
        title = URL_IN_TITLE.sub("", title).strip()[:TITLE_LIMIT]
        link = (node.findtext("link") or "").strip()
        if RELEVANT.search(title) and link.startswith(("https://", "http://")):
            items.append({"id": "news:" + hashlib.sha256(link.encode()).hexdigest()[:20],
                          "title": title, "link": link, "source": source})
    return items[:FEED_LIMIT]


def collect_extras(db: Database, http: httpx.Client | None = None) -> None:
    """Each source is independent: a failure keeps what was stored before.

    Any error is caught on purpose: a malformed answer must not stop tender collection.
    """
    http = http or httpx.Client(timeout=30, follow_redirects=True,
                                headers={"User-Agent": "rami-alerts/0.1"})
    try:
        offers = [o for row in _records(http, NO_LOTTERY_RESOURCE) if (o := parse_offer(row))]
        db.replace_offers(offers)
    except Exception as error:
        log.warning("apartments dataset failed: %s", type(error).__name__)
    try:
        if stats := town_stats(_records(http, HISTORY_RESOURCE)):
            db.set_meta("town_stats", stats)
    except Exception as error:
        log.warning("lottery history failed: %s", type(error).__name__)
    for source, url in FEEDS.items():
        try:
            response = http.get(url)
            response.raise_for_status()
            db.add_news(parse_feed(source, response.content))
        except Exception as error:
            log.warning("feed %s failed: %s", source, type(error).__name__)
