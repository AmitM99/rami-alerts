import json
from datetime import datetime
from pathlib import Path

import pytest
import time_machine

from rami_alerts.db import Database
from rami_alerts.models import TZ
from rami_alerts.rami import parse_towns

FIXTURES = Path(__file__).parent / "fixtures"
# The day the fixtures were captured.
NOW = datetime(2026, 12, 26, 12, tzinfo=TZ)


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def frozen_date():
    """The captured tenders have real closing dates: run every test as of the capture day."""
    with time_machine.travel(NOW, tick=True):
        yield


@pytest.fixture
def rows():
    return load("search.json")


@pytest.fixture
def towns():
    return parse_towns(load("yeshuvim.json"))


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


class FakeClient:
    """Serves the captured responses in place of the network."""

    def __init__(self):
        self.rows = load("search.json")
        self.tags = load("population_map.json")
        self.detail_calls = []
        self.lots = {}

    def search(self, population=None):
        return self.rows

    def towns(self):
        return parse_towns(load("yeshuvim.json"))

    def population_map(self):
        tags = {}
        for code, ids in self.tags.items():
            for tender_id in ids:
                tags.setdefault(tender_id, set()).add(int(code))
        return tags

    def details(self, tender_id):
        self.detail_calls.append(tender_id)
        if tender_id in self.lots:
            return {"Tik": self.lots[tender_id]}
        path = FIXTURES / "details" / f"{tender_id}.json"
        return load(f"details/{tender_id}.json") if path.exists() else {"Tik": []}


@pytest.fixture
def client():
    return FakeClient()
