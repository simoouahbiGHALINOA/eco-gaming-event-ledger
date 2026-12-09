"""Append-only, hash-linked event storage for game sessions."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Iterator, Mapping
from uuid import uuid4

_EVENT_TYPE = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
_GENESIS_DIGEST = "0" * 64


@dataclass(frozen=True, slots=True)
class GameEvent:
    """An immutable event as persisted in the ledger."""

    sequence: int
    event_id: str
    session_id: str
    event_type: str
    player_id: str | None
    occurred_at: str
    payload: dict[str, object]
    previous_digest: str
    digest: str


def _required_text(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    value = value.strip()
    if not value:
        raise ValueError(f"{field} cannot be empty")
    return value


def _timestamp(value: str | datetime | None) -> str:
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("occurred_at must be a timezone-aware ISO 8601 timestamp") from error
    else:
        raise TypeError("occurred_at must be an ISO 8601 string or datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("occurred_at must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _canonical_payload(payload: Mapping[str, object]) -> str:
    if not isinstance(payload, Mapping):
        raise TypeError("payload must be a mapping")
    normalized = dict(payload)
    if any(not isinstance(key, str) for key in normalized):
        raise TypeError("payload keys must be strings")
    try:
        return json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise ValueError(f"payload must contain only finite JSON values: {error}") from error


def _digest(
    sequence: int,
    event_id: str,
    session_id: str,
    event_type: str,
    player_id: str | None,
    occurred_at: str,
    payload: str,
    previous_digest: str,
) -> str:
    body = json.dumps(
        {
            "sequence": sequence,
            "event_id": event_id,
            "session_id": session_id,
            "event_type": event_type,
            "player_id": player_id,
            "occurred_at": occurred_at,
            "payload": json.loads(payload),
            "previous_digest": previous_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class GamingEventLedger:
    """Persist validated game events in an immutable, tamper-evident sequence."""

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    session_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    player_id TEXT,
                    occurred_at TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    previous_digest TEXT NOT NULL,
                    digest TEXT NOT NULL UNIQUE
                );
                CREATE INDEX IF NOT EXISTS events_session_sequence
                    ON events(session_id, sequence);
                CREATE TRIGGER IF NOT EXISTS events_no_update
                    BEFORE UPDATE ON events
                    BEGIN
                        SELECT RAISE(ABORT, 'ledger events are append-only');
                    END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete
                    BEFORE DELETE ON events
                    BEGIN
                        SELECT RAISE(ABORT, 'ledger events are append-only');
                    END;
                """
            )

    def _open_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = self._open_connection()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _event(row: sqlite3.Row) -> GameEvent:
        return GameEvent(
            sequence=row["sequence"],
            event_id=row["event_id"],
            session_id=row["session_id"],
            event_type=row["event_type"],
            player_id=row["player_id"],
            occurred_at=row["occurred_at"],
            payload=json.loads(row["payload"]),
            previous_digest=row["previous_digest"],
            digest=row["digest"],
        )

    def append(
        self,
        event_type: str,
        *,
        session_id: str,
        payload: Mapping[str, object],
        event_id: str | None = None,
        player_id: str | None = None,
        occurred_at: str | datetime | None = None,
    ) -> GameEvent:
        """Validate and atomically append an event to the global digest chain."""
        event_type = _required_text(event_type, "event_type")
        if not _EVENT_TYPE.fullmatch(event_type):
            raise ValueError(
                "event_type must start with a lowercase letter and contain only "
                "lowercase letters, digits, '.', '_' or '-'"
            )
        session_id = _required_text(session_id, "session_id")
        event_id = str(uuid4()) if event_id is None else _required_text(event_id, "event_id")
        if player_id is not None:
            player_id = _required_text(player_id, "player_id")
        occurred_at = _timestamp(occurred_at)
        encoded_payload = _canonical_payload(payload)

        connection = self._open_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT sequence, digest FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            sequence = 1 if previous is None else previous["sequence"] + 1
            previous_digest = _GENESIS_DIGEST if previous is None else previous["digest"]
            if connection.execute(
                "SELECT 1 FROM events WHERE event_id = ?", (event_id,)
            ).fetchone():
                raise ValueError(f"event_id already exists: {event_id}")
            digest = _digest(
                sequence,
                event_id,
                session_id,
                event_type,
                player_id,
                occurred_at,
                encoded_payload,
                previous_digest,
            )
            connection.execute(
                """
                INSERT INTO events(
                    sequence, event_id, session_id, event_type, player_id,
                    occurred_at, payload, previous_digest, digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sequence,
                    event_id,
                    session_id,
                    event_type,
                    player_id,
                    occurred_at,
                    encoded_payload,
                    previous_digest,
                    digest,
                ),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return GameEvent(
            sequence=sequence,
            event_id=event_id,
            session_id=session_id,
            event_type=event_type,
            player_id=player_id,
            occurred_at=occurred_at,
            payload=json.loads(encoded_payload),
            previous_digest=previous_digest,
            digest=digest,
        )

    def read_events(
        self,
        *,
        session_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[GameEvent]:
        """Read events in append order, optionally scoped to a session."""
        if isinstance(after_sequence, bool) or not isinstance(after_sequence, int):
            raise TypeError("after_sequence must be an integer")
        if after_sequence < 0:
            raise ValueError("after_sequence cannot be negative")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer between 1 and 1000")
        sql = "SELECT * FROM events WHERE sequence > ?"
        parameters: list[object] = [after_sequence]
        if session_id is not None:
            sql += " AND session_id = ?"
            parameters.append(_required_text(session_id, "session_id"))
        sql += " ORDER BY sequence LIMIT ?"
        parameters.append(limit)
        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._event(row) for row in rows]

    def get_event(self, event_id: str) -> GameEvent | None:
        """Look up one event by its unique identifier."""
        event_id = _required_text(event_id, "event_id")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)
            ).fetchone()
        return None if row is None else self._event(row)

    def verify(self) -> bool:
        """Check SQLite integrity, sequence continuity, and every chained digest."""
        with self._connect() as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            rows = connection.execute("SELECT * FROM events ORDER BY sequence").fetchall()
        if integrity is None or integrity[0] != "ok":
            return False
        previous_digest = _GENESIS_DIGEST
        for expected_sequence, row in enumerate(rows, start=1):
            if row["sequence"] != expected_sequence:
                return False
            if row["previous_digest"] != previous_digest:
                return False
            try:
                payload = json.loads(row["payload"])
                if not isinstance(payload, dict) or _canonical_payload(payload) != row["payload"]:
                    return False
                calculated = _digest(
                    row["sequence"],
                    row["event_id"],
                    row["session_id"],
                    row["event_type"],
                    row["player_id"],
                    row["occurred_at"],
                    row["payload"],
                    row["previous_digest"],
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                return False
            if row["digest"] != calculated:
                return False
            previous_digest = row["digest"]
        return True


__all__ = ["GameEvent", "GamingEventLedger"]
