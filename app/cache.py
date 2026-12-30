"""SQLite-backed lookup cache (and, from step 7, sightings).

One small file (data/whatsup.db by default, gitignored). All access happens on the asyncio
event-loop thread, and queries are tiny, so plain sqlite3 is fine even on a Pi 3.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

DAY = 86400.0

# How long cached answers stay valid, by kind. Routes can change over a season;
# aircraft facts (type, registration) basically never do. "Not found" answers are retried after a day.
FOUND_TTL = {"route": 30 * DAY, "aircraft": 365 * DAY}
NOT_FOUND_TTL = 1 * DAY

SCHEMA = """
CREATE TABLE IF NOT EXISTS lookups (
    kind     TEXT NOT NULL,      -- 'route' (key = callsign) or 'aircraft' (key = hex)
    key      TEXT NOT NULL,
    found    INTEGER NOT NULL,   -- 1 = data present, 0 = API said unknown
    data     TEXT,               -- JSON, parsed/normalised
    fetched  REAL NOT NULL,      -- unix time
    PRIMARY KEY (kind, key)
);
"""

MISSING = object()  # sentinel: nothing cached (or expired)


class Cache:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    def get(self, kind: str, key: str, now: float | None = None) -> Any:
        """Return cached data, None for a cached "not found", or MISSING if we should look it up."""
        now = now if now is not None else time.time()
        with self._lock:
            row = self._db.execute(
                "SELECT found, data, fetched FROM lookups WHERE kind=? AND key=?", (kind, key)
            ).fetchone()
        if row is None:
            return MISSING
        found, data, fetched = row
        ttl = FOUND_TTL.get(kind, 30 * DAY) if found else NOT_FOUND_TTL
        if now - fetched > ttl:
            return MISSING
        return json.loads(data) if found else None

    def put(self, kind: str, key: str, data: Any | None, now: float | None = None) -> None:
        """Store a result. data=None records "the API doesn't know this one"."""
        now = now if now is not None else time.time()
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO lookups (kind, key, found, data, fetched) VALUES (?,?,?,?,?)",
                (kind, key, int(data is not None), json.dumps(data) if data is not None else None, now),
            )

    def count(self, kind: str | None = None) -> int:
        with self._lock:
            if kind:
                return self._db.execute("SELECT COUNT(*) FROM lookups WHERE kind=?", (kind,)).fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM lookups").fetchone()[0]

    def close(self) -> None:
        self._db.close()
