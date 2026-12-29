"""SQLite persistence for sessions. It only accepts redacted models."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from specglean.capture.model import Exchange, Location

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE session (
    id INTEGER PRIMARY KEY,
    start TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    stop_reason TEXT
);
CREATE TABLE exchange (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES session (id) ON DELETE CASCADE,
    document TEXT NOT NULL
);
CREATE INDEX exchange_session ON exchange (session_id);
CREATE TABLE blocked (
    session_id INTEGER NOT NULL REFERENCES session (id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    method TEXT NOT NULL,
    origin TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (session_id, reason, method, origin)
);
"""


class StoreError(RuntimeError):
    """The file exists but is not a database this version can use."""


@dataclass(frozen=True, slots=True)
class SessionRow:
    id: int
    start: list[Location]
    started_at: str
    finished_at: str | None
    stop_reason: str | None


@dataclass(frozen=True, slots=True)
class BlockedRow:
    reason: str
    method: str
    origin: str
    count: int


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    @classmethod
    @contextmanager
    def open(cls, path: Path) -> Iterator["Store"]:
        connection = sqlite3.connect(path)
        try:
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                tables = connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
            except sqlite3.DatabaseError as error:
                raise StoreError(f"{path} is not a SQLite database") from error
            if version == 0 and tables == 0:
                connection.executescript(f"{_SCHEMA} PRAGMA user_version = {SCHEMA_VERSION};")
            elif version != SCHEMA_VERSION:
                raise StoreError(f"{path} was not created by this version of specglean")
            connection.execute("PRAGMA foreign_keys = ON")
            yield cls(connection)
        finally:
            connection.close()

    def start_session(self, start: list[Location]) -> int:
        document = json.dumps([location.model_dump(mode="json") for location in start])
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO session (start, started_at) VALUES (?, ?)", (document, _now())
            )
        if cursor.lastrowid is None:  # pragma: no cover - INSERT always sets it
            raise StoreError("SQLite did not return a session id")
        return cursor.lastrowid

    def finish_session(self, session_id: int, stop_reason: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE session SET finished_at = ?, stop_reason = ? WHERE id = ?",
                (_now(), stop_reason, session_id),
            )

    def add_exchange(self, session_id: int, exchange: Exchange) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO exchange (session_id, document) VALUES (?, ?)",
                (session_id, exchange.model_dump_json(exclude_defaults=False)),
            )

    def add_blocked(self, session_id: int, reason: str, method: str, origin: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO blocked VALUES (?, ?, ?, ?, 1) ON CONFLICT DO UPDATE "
                "SET count = count + 1",
                (session_id, reason, method, origin),
            )

    def latest_session(self) -> int | None:
        row = self._db.execute("SELECT max(id) FROM session").fetchone()
        return None if row[0] is None else int(row[0])

    def session(self, session_id: int) -> SessionRow | None:
        row = self._db.execute(
            "SELECT id, start, started_at, finished_at, stop_reason FROM session WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        start = [Location.model_validate(item) for item in json.loads(row[1])]
        return SessionRow(row[0], start, *row[2:])

    def exchanges(self, session_id: int) -> list[Exchange]:
        rows = self._db.execute(
            "SELECT document FROM exchange WHERE session_id = ? ORDER BY id", (session_id,)
        )
        return [Exchange.model_validate_json(document) for (document,) in rows]

    def blocked(self, session_id: int) -> list[BlockedRow]:
        rows = self._db.execute(
            "SELECT reason, method, origin, count FROM blocked WHERE session_id = ? "
            "ORDER BY count DESC, reason, method, origin",
            (session_id,),
        )
        return [BlockedRow(*row) for row in rows]
