"""Client and parsers for the public endpoints behind the RAMI tenders site."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

import httpx

from . import codes
from .models import Lot, Tender, parse_date

BASE_URL = "https://apps.land.gov.il/MichrazimSite/api"
DELAY_SECONDS = 1.5
ATTEMPTS = 3
LOTTERY = 2


class RamiClient:
    """Sequential client with a fixed pause between requests, to stay gentle."""

    def __init__(self, http: httpx.Client | None = None, delay: float = DELAY_SECONDS):
        self._http = http or httpx.Client(
            timeout=30, headers={"User-Agent": "rami-alerts/0.1", "Accept": "application/json"}
        )
        self._delay = delay
        self._last = 0.0

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(1, ATTEMPTS + 1):
            wait = self._last + self._delay * attempt**2 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                response = self._http.request(method, f"{BASE_URL}/{path}", **kwargs)
                response.raise_for_status()
                return response.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                status = getattr(getattr(error, "response", None), "status_code", 500)
                if attempt == ATTEMPTS or (status < 500 and status != 429):
                    raise
            finally:
                self._last = time.monotonic()

    def search(self, population: int | None = None) -> list[dict]:
        body: dict[str, Any] = {"ActiveMichraz": True, "ActiveQuickSearch": False}
        if population is not None:
            body["Uchlusiya"] = [population]
        rows = self._request("POST", "SearchApi/Search", json=body)
        if not isinstance(rows, list):
            raise ValueError("unexpected search response")
        return rows

    def population_map(self) -> dict[int, set[int]]:
        """tender id -> population codes, using one filtered search per code."""
        tags: dict[int, set[int]] = {}
        for code in codes.POPULATION_CODES:
            for row in self.search(population=code):
                tags.setdefault(row["MichrazID"], set()).add(code)
        return tags

    def details(self, tender_id: int) -> dict:
        data = self._request("GET", "MichrazDetailsApi/Get", params={"michrazID": tender_id})
        if not isinstance(data, dict):
            raise ValueError("unexpected details response")
        return data

    def towns(self) -> dict[int, str]:
        return parse_towns(self._request("GET", "YeshuvimApi/Get"))


def parse_towns(rows: list[dict]) -> dict[int, str]:
    return {
        row["mtysvSemelYishuv"]: (row.get("mtysvShemYishuv") or "").strip()
        for row in rows
        if row.get("mtysvSemelYishuv")
    }


def _date(value: Any) -> str | None:
    """Keep only dates that can be read back."""
    try:
        return value if parse_date(value) else None
    except (TypeError, ValueError):
        return None


def parse_row(row: dict, towns: dict[int, str], populations: set[int] = frozenset()) -> Tender:
    town_code = row.get("KodYeshuv") or None
    return Tender(
        id=row["MichrazID"],
        name=row.get("MichrazName") or str(row["MichrazID"]),
        kind=row.get("KodSugMichraz") or 0,
        region=row.get("KodMerchav") or 0,
        purpose=row.get("KodYeudMichraz") or 0,
        town_code=town_code,
        town=towns.get(town_code, ""),
        neighborhood=(row.get("Shchuna") or "").strip(),
        units=int(_positive(row.get("YechidotDiur")) or 0) or None,
        published=_date(row.get("PirsumDate")),
        opens=_date(row.get("PtichaDate")),
        closes=_date(row.get("SgiraDate")),
        booklet_updated=_date(row.get("ChoveretUpdateDate")),
        has_booklet=bool(row.get("PublishedChoveret")),
        populations=tuple(sorted(populations)),
    )


def _positive(value: Any, above: float = 0) -> float | None:
    return float(value) if isinstance(value, (int, float)) and value > above else None


def parse_lots(details: dict) -> tuple[Lot, ...]:
    """Zero and placeholder values are treated as "not published".

    Lottery tenders have no minimum price: the land price is fixed in advance and published
    in SchumZchiya, even before there is a winner.
    """
    lottery = details.get("KodSugMichraz") == LOTTERY
    return tuple(
        Lot(
            area=_positive(lot.get("Shetach"), above=1),
            min_price=_positive(lot.get("MechirSaf"))
            or (_positive(lot.get("SchumZchiya")) if lottery else None),
            development_cost=_positive(lot.get("HotzaotPituach")),
        )
        for lot in details.get("Tik") or []
        if isinstance(lot, dict)
    )


def with_details(tender: Tender, details: dict) -> Tender:
    return replace(tender, lots=parse_lots(details))
