"""SQLite storage: tenders, their change history, user profiles and sent alerts."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from .models import TZ, Profile, Tender

SCHEMA = """
CREATE TABLE IF NOT EXISTS delivered (chat_id INTEGER PRIMARY KEY, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tenders (
    id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    details_at TEXT
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    old TEXT,
    new TEXT,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY,
    profile TEXT NOT NULL,
    change_cursor INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sent (
    chat_id INTEGER NOT NULL,
    tender_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (chat_id, tender_id, kind)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sent_items (
    chat_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    PRIMARY KEY (chat_id, item_id)
);
CREATE TABLE IF NOT EXISTS towns (code INTEGER PRIMARY KEY, name TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        # Profiles hold personal details: keep the file private to its owner.
        Path(path).touch(mode=0o600, exist_ok=True)
        os.chmod(path, 0o600)
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        # /stop promises deletion: overwrite deleted rows instead of leaving them in the file.
        self.conn.execute("PRAGMA secure_delete=ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # tenders

    def tender(self, tender_id: int) -> Tender | None:
        row = self.conn.execute("SELECT data FROM tenders WHERE id=?", (tender_id,)).fetchone()
        return Tender.from_dict(json.loads(row["data"])) if row else None

    def active_tenders(self) -> list[Tender]:
        rows = self.conn.execute("SELECT data FROM tenders WHERE active=1").fetchall()
        return [Tender.from_dict(json.loads(r["data"])) for r in rows]

    def save_tender(self, tender: Tender, details_fetched: bool,
                    changes: tuple[tuple[str, object, object], ...] = (),
                    details_stale: bool = False) -> None:
        """Store a tender together with its changes, so neither is saved without the other."""
        stamp = _now() if details_fetched else None
        with self.conn:
            self.conn.execute(
                "INSERT INTO tenders (id, data, active, details_at) VALUES (?,?,1,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data, active=1, "
                "details_at=COALESCE(excluded.details_at, tenders.details_at)",
                (tender.id, json.dumps(tender.to_dict(), ensure_ascii=False), stamp),
            )
            if details_stale:
                self.conn.execute("UPDATE tenders SET details_at=NULL WHERE id=?", (tender.id,))
            for field, old, new in changes:
                self._insert_change(tender.id, field, old, new)

    def has_details(self, tender_id: int) -> bool:
        row = self.conn.execute("SELECT details_at FROM tenders WHERE id=?", (tender_id,)).fetchone()
        return bool(row and row["details_at"])

    def stale_details(self, limit: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT id FROM tenders WHERE active=1 ORDER BY details_at IS NOT NULL, details_at LIMIT ?",
            (limit,),
        ).fetchall()
        return [r["id"] for r in rows]

    def missing_details(self) -> set[int]:
        rows = self.conn.execute("SELECT id FROM tenders WHERE details_at IS NULL").fetchall()
        return {r["id"] for r in rows}

    def deactivate_except(self, seen: set[int]) -> int:
        gone = [t.id for t in self.active_tenders() if t.id not in seen]
        with self.conn:
            self.conn.executemany("UPDATE tenders SET active=0 WHERE id=?", [(i,) for i in gone])
        return len(gone)

    # changes

    def add_change(self, tender_id: int, field: str, old: object, new: object) -> None:
        with self.conn:
            self._insert_change(tender_id, field, old, new)

    def _insert_change(self, tender_id: int, field: str, old: object, new: object) -> None:
        self.conn.execute(
            "INSERT INTO changes (tender_id, field, old, new, at) VALUES (?,?,?,?,?)",
            (tender_id, field, json.dumps(old), json.dumps(new), _now()),
        )

    def changes_after(self, cursor: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM changes WHERE id>? ORDER BY id", (cursor,)).fetchall()

    def last_change_id(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id),0) FROM changes").fetchone()[0]

    # users

    def save_profile(self, chat_id: int, profile: Profile) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO users (chat_id, profile, change_cursor) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET profile=excluded.profile",
                (chat_id, json.dumps(profile.to_dict()), self.last_change_id()),
            )

    def profile(self, chat_id: int) -> Profile | None:
        row = self.conn.execute("SELECT profile FROM users WHERE chat_id=?", (chat_id,)).fetchone()
        return Profile.from_dict(json.loads(row["profile"])) if row else None

    def users(self) -> list[tuple[int, Profile, int]]:
        rows = self.conn.execute("SELECT chat_id, profile, change_cursor FROM users").fetchall()
        return [
            (r["chat_id"], Profile.from_dict(json.loads(r["profile"])), r["change_cursor"])
            for r in rows
        ]

    def set_change_cursor(self, chat_id: int, cursor: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE users SET change_cursor=? WHERE chat_id=?", (cursor, chat_id))

    def delivered_at(self, chat_id: int) -> datetime | None:
        row = self.conn.execute("SELECT at FROM delivered WHERE chat_id=?", (chat_id,)).fetchone()
        return datetime.fromisoformat(row["at"]) if row else None

    def mark_delivered(self, chat_id: int, at: datetime) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO delivered VALUES (?,?)",
                              (chat_id, at.isoformat()))

    def delete_user(self, chat_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM delivered WHERE chat_id=?", (chat_id,))
            self.conn.execute("DELETE FROM users WHERE chat_id=?", (chat_id,))
            self.conn.execute("DELETE FROM sent WHERE chat_id=?", (chat_id,))
            self.conn.execute("DELETE FROM sent_items WHERE chat_id=?", (chat_id,))

    def was_sent(self, chat_id: int, tender_id: int, kind: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sent WHERE chat_id=? AND tender_id=? AND kind=?",
            (chat_id, tender_id, kind),
        ).fetchone() is not None

    def mark_sent(self, chat_id: int, tender_id: int, kind: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO sent (chat_id, tender_id, kind) VALUES (?,?,?)",
                (chat_id, tender_id, kind),
            )

    # apartment offers and news

    def replace_offers(self, offers: list[dict]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM items WHERE kind='offer'")
            self._insert_items("offer", offers)

    def add_news(self, news: list[dict]) -> None:
        with self.conn:
            self._insert_items("news", news)

    def _insert_items(self, kind: str, items: list[dict]) -> None:
        self.conn.executemany(
            "INSERT OR IGNORE INTO items (id, kind, data) VALUES (?,?,?)",
            [(i["id"], kind, json.dumps(i, ensure_ascii=False)) for i in items],
        )

    def items(self, kind: str) -> list[dict]:
        """Newest first."""
        rows = self.conn.execute(
            "SELECT data FROM items WHERE kind=? ORDER BY rowid DESC", (kind,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def item_was_sent(self, chat_id: int, item_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sent_items WHERE chat_id=? AND item_id=?", (chat_id, item_id)
        ).fetchone() is not None

    def mark_item_sent(self, chat_id: int, item_id: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO sent_items VALUES (?,?)", (chat_id, item_id))

    # meta

    def set_meta(self, key: str, value: object) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)",
                              (key, json.dumps(value, ensure_ascii=False)))

    def get_meta(self, key: str, default: object = None) -> object:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def mark_collected(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('collected_at', ?)", (_now(),))

    def collected_at(self) -> datetime | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key='collected_at'").fetchone()
        return datetime.fromisoformat(row["value"]) if row else None

    # towns

    def save_towns(self, towns: dict[int, str]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO towns (code, name) VALUES (?,?)", towns.items()
            )

    def towns(self) -> dict[int, str]:
        return {r["code"]: r["name"] for r in self.conn.execute("SELECT code, name FROM towns")}
