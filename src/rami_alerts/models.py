from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jerusalem")


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


@dataclass(frozen=True)
class Lot:
    """One plot or complex inside a tender. None means the source did not publish it."""

    area: float | None = None
    min_price: float | None = None
    development_cost: float | None = None

    @property
    def total_cost(self) -> float | None:
        if self.min_price is None:
            return None
        return self.min_price + (self.development_cost or 0)


@dataclass(frozen=True)
class Tender:
    id: int
    name: str
    kind: int
    region: int
    purpose: int
    town_code: int | None = None
    town: str = ""
    neighborhood: str = ""
    units: int | None = None
    published: str | None = None
    opens: str | None = None
    closes: str | None = None
    booklet_updated: str | None = None
    has_booklet: bool = False
    populations: tuple[int, ...] = ()
    lots: tuple[Lot, ...] = ()

    @property
    def url(self) -> str:
        return f"https://apps.land.gov.il/MichrazimSite/#/michraz/{self.id}"

    def is_open(self, now: datetime) -> bool:
        """Whether offers can be submitted already. Closed tenders are filtered elsewhere."""
        opens = parse_date(self.opens)
        return opens is None or opens <= now

    @property
    def place(self) -> str:
        parts = dict.fromkeys(p for p in (self.town, self.neighborhood) if p)  # often identical
        return ", ".join(parts) or "מיקום לא צוין"

    @property
    def cheapest_cost(self) -> float | None:
        costs = [lot.total_cost for lot in self.lots if lot.total_cost is not None]
        return min(costs) if costs else None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Tender:
        return cls(
            **{
                **data,
                "populations": tuple(data.get("populations", ())),
                "lots": tuple(Lot(**lot) for lot in data.get("lots", ())),
            }
        )


EVENTS = ("new", "opened", "booklet", "changes")
REMINDER_DAYS = (14, 7, 3, 1)
HOURS = (8, 13, 19)  # when alerts can be sent; data is collected at the first one


@dataclass
class Profile:
    """What the user told the bot. Empty preference lists mean "no restriction"."""

    reservist: bool = False
    active_reservist: bool = False
    combat_reservist: bool = False
    homeless: bool = False
    disability: bool = False
    minority_security: bool = False
    home_town: int | None = None
    regions: list[int] = field(default_factory=list)
    towns: list[int] = field(default_factory=list)
    purposes: list[int] = field(default_factory=list)
    kinds: list[int] = field(default_factory=lambda: [1, 2])
    budget: int | None = None
    min_area: int | None = None
    apartments: bool = False  # also send "Dira BeHanaha" offers and announcements
    # Saved filter: applies to the list and to the alerts.
    only_open: bool = False
    only_booklet: bool = False
    # Alert settings.
    events: list[str] = field(default_factory=lambda: list(EVENTS))
    reminders: list[int] = field(default_factory=lambda: [3])  # days before closing
    hour: int = 8

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Profile:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)
