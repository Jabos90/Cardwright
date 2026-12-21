"""Cardwright's own local data: data/cardwright.db (SQLite), created on first run.

Holds scans that changed something, the decks last seen in Arena's log, and small facts
(see docs/plan-local-data-and-history.md). Arena's own files are never written.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .logparse import Deck

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    taken_at TEXT NOT NULL,       -- ISO 8601, UTC
    trigger TEXT NOT NULL,        -- manual, session, BoosterChamber, DeckBuilder, Store, import
    raw TEXT NOT NULL             -- reader output as received
);
CREATE TABLE IF NOT EXISTS changes (  -- History: what one stored scan changed, compact (core/history.py record())
    scan_id INTEGER PRIMARY KEY,  -- the scan it ends at
    taken_at TEXT NOT NULL,
    trigger TEXT NOT NULL,
    data TEXT NOT NULL            -- JSON: changed cards before/after, currencies, packs; or a baseline
);
CREATE TABLE IF NOT EXISTS decks (
    deck_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,           -- JSON of the Deck
    seen_at TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def deck_to_json(d: Deck) -> str:
    zones = None if d.zones is None else {z: {str(g): n for g, n in c.items()} for z, c in d.zones.items()}
    return json.dumps({"deck_id": d.deck_id, "name": d.name, "description": d.description,
                       "attributes": d.attributes, "zones": zones, "source_line": d.source_line,
                       "skins": {str(g): c for g, c in d.skins.items()}})


def deck_from_json(s: str) -> Deck:
    o = json.loads(s)
    zones = None if o["zones"] is None else {z: {int(g): n for g, n in c.items()} for z, c in o["zones"].items()}
    return Deck(o["deck_id"], o["name"], o["description"], o["attributes"], zones, o.get("source_line", 0),
                {int(g): c for g, c in (o.get("skins") or {}).items()})


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        # one connection for every thread (the page's requests, the log watcher, scans): every
        # use takes the lock, reads too. Two threads using it at once fail with sqlite3's
        # "bad parameter or other API misuse".
        self._lock = threading.Lock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.executescript(SCHEMA)
        self.con.commit()

    # -- meta ----------------------------------------------------------------------------
    def _all(self, sql: str, args: tuple = ()) -> list[tuple]:
        """A read, under the lock (see __init__)."""
        with self._lock:
            return self.con.execute(sql, args).fetchall()

    def get(self, key: str, default=None):
        row = next(iter(self._all("SELECT value FROM meta WHERE key = ?", (key,))), None)
        return json.loads(row[0]) if row else default

    def put(self, key: str, value) -> None:
        with self._lock, self.con:
            self.con.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (key, json.dumps(value)))

    # -- scans ---------------------------------------------------------------------------
    def add_scan(self, taken_at: datetime, trigger: str, raw: str) -> int:
        with self._lock, self.con:
            cur = self.con.execute("INSERT INTO scans(taken_at, trigger, raw) VALUES(?, ?, ?)",
                                   (taken_at.astimezone(timezone.utc).isoformat(), trigger, raw))
            return cur.lastrowid

    def scans(self) -> list[tuple[int, str, str, str]]:
        """(id, taken_at, trigger, raw), oldest first."""
        return self._all("SELECT id, taken_at, trigger, raw FROM scans ORDER BY taken_at, id")

    def latest_scan(self) -> tuple[int, str, str, str] | None:
        return next(iter(self._all("SELECT id, taken_at, trigger, raw FROM scans ORDER BY taken_at DESC, id DESC LIMIT 1")), None)

    def add_change(self, scan_id: int, taken_at: str, trigger: str, data: dict) -> None:
        with self._lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO changes(scan_id, taken_at, trigger, data) VALUES(?, ?, ?, ?)",
                             (scan_id, taken_at, trigger, json.dumps(data, separators=(",", ":"))))

    def changes(self) -> list[tuple[int, str, str, dict]]:
        """(scan id, taken_at, trigger, record), oldest first."""
        return [(i, t, g, json.loads(d)) for i, t, g, d in
                self._all("SELECT scan_id, taken_at, trigger, data FROM changes ORDER BY taken_at, scan_id")]

    def prune_scans(self, keep: int) -> int:
        """Delete full scans past the newest `keep`, but only those whose change record (History)
        is stored. Returns how many were deleted."""
        with self._lock, self.con:
            cur = self.con.execute(
                "DELETE FROM scans WHERE id IN (SELECT scan_id FROM changes) AND id NOT IN "
                "(SELECT id FROM scans ORDER BY taken_at DESC, id DESC LIMIT ?)", (keep,))
            return cur.rowcount

    def used_bytes(self) -> int:
        """The bytes the database holds (its file, less pages freed for reuse)."""
        with self._lock:
            size, = self.con.execute("PRAGMA page_size").fetchone()
            pages, = self.con.execute("PRAGMA page_count").fetchone()
            free, = self.con.execute("PRAGMA freelist_count").fetchone()
        return (pages - free) * size

    def prune_changes(self, max_bytes: int) -> int:
        """Past `max_bytes`, delete the oldest History records (a hundredth of them at a time)
        until under it; freed pages are reused, so the file stops growing. Returns how many."""
        gone = 0
        while self.used_bytes() > max_bytes:
            with self._lock, self.con:
                n, = self.con.execute("SELECT count(*) FROM changes").fetchone()
                if not n:
                    break
                gone += self.con.execute(
                    "DELETE FROM changes WHERE scan_id IN (SELECT scan_id FROM changes "
                    "ORDER BY taken_at, scan_id LIMIT ?)", (max(1, n // 100),)).rowcount
        return gone

    def scan_count(self) -> int:
        return self._all("SELECT count(*) FROM scans")[0][0]

    def has_scans(self) -> bool:
        return bool(self._all("SELECT 1 FROM scans LIMIT 1"))

    # -- decks ---------------------------------------------------------------------------
    def sync_decks(self, decks: dict[str, Deck], full: bool) -> None:
        """Store the log's decks. full: the log carried the whole deck list (client startup),
        so stored decks missing from it were deleted."""
        now = _now()
        with self._lock, self.con:
            for d in decks.values():
                self.con.execute("INSERT INTO decks(deck_id, data, seen_at, deleted) VALUES(?, ?, ?, 0) "
                                 "ON CONFLICT(deck_id) DO UPDATE SET data = excluded.data, seen_at = excluded.seen_at, deleted = 0",
                                 (d.deck_id, deck_to_json(d), now))
            if full:
                ids = list(decks)
                marks = ",".join("?" * len(ids))
                self.con.execute(f"UPDATE decks SET deleted = 1 WHERE deck_id NOT IN ({marks})" if ids
                                 else "UPDATE decks SET deleted = 1", ids)

    def decks(self) -> dict[str, Deck]:
        rows = self._all("SELECT data FROM decks WHERE deleted = 0")
        return {d.deck_id: d for d in (deck_from_json(r[0]) for r in rows)}
