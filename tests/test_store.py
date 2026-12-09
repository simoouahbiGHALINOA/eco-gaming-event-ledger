import sqlite3
import tempfile
import unittest
from pathlib import Path

from eco_gaming_event_ledger import GamingEventLedger


class GamingEventLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary_directory.name) / "game-events.sqlite3"
        self.ledger = GamingEventLedger(self.database)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_append_persists_and_verifies_a_hash_linked_sequence(self) -> None:
        first = self.ledger.append(
            "match_started",
            event_id="event-1",
            session_id="session-1",
            player_id="player-7",
            occurred_at="2026-01-02T03:04:05+02:00",
            payload={"mode": "ranked", "map": "harbor"},
        )
        second = self.ledger.append(
            "score_updated",
            event_id="event-2",
            session_id="session-1",
            player_id="player-7",
            occurred_at="2026-01-02T01:05:00Z",
            payload={"score": 250},
        )
        reopened = GamingEventLedger(self.database)

        self.assertEqual(1, first.sequence)
        self.assertEqual(2, second.sequence)
        self.assertEqual(first.digest, second.previous_digest)
        self.assertEqual("2026-01-02T01:04:05.000000Z", first.occurred_at)
        self.assertEqual(["event-1", "event-2"], [
            event.event_id for event in reopened.read_events(session_id="session-1")
        ])
        self.assertEqual(second, reopened.get_event("event-2"))
        self.assertTrue(reopened.verify())

    def test_rejects_invalid_events_and_duplicate_ids(self) -> None:
        for invalid_type in ("", "MatchStarted", "match started"):
            with self.subTest(event_type=invalid_type):
                with self.assertRaises(ValueError):
                    self.ledger.append(
                        invalid_type,
                        session_id="session-1",
                        payload={},
                    )
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.ledger.append(
                "match_started",
                session_id="session-1",
                occurred_at="2026-01-02T03:04:05",
                payload={},
            )
        with self.assertRaisesRegex(ValueError, "finite JSON"):
            self.ledger.append(
                "score_updated",
                session_id="session-1",
                payload={"score": float("nan")},
            )
        self.ledger.append("match_started", event_id="unique", session_id="s1", payload={})
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.ledger.append(
                "match_ended", event_id="unique", session_id="s1", payload={}
            )
        self.assertEqual(1, len(self.ledger.read_events()))

    def test_database_enforces_append_only_and_integrity_check_detects_tampering(self) -> None:
        self.ledger.append(
            "match_started", event_id="event-1", session_id="session-1", payload={"map": "harbor"}
        )
        connection = sqlite3.connect(self.database)
        try:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                connection.execute(
                    "UPDATE events SET event_type = 'score_updated' WHERE event_id = 'event-1'"
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                connection.execute("DELETE FROM events WHERE event_id = 'event-1'")
            connection.rollback()
            connection.execute("DROP TRIGGER events_no_update")
            connection.execute(
                "UPDATE events SET payload = '{\"map\":\"changed\"}' WHERE event_id = 'event-1'"
            )
            connection.commit()
        finally:
            connection.close()

        self.assertFalse(self.ledger.verify())

    def test_read_validates_pagination_and_filters_sessions(self) -> None:
        self.ledger.append("player_joined", session_id="a", payload={"player": "one"})
        self.ledger.append("player_joined", session_id="b", payload={"player": "two"})
        self.ledger.append("match_started", session_id="a", payload={"mode": "casual"})

        self.assertEqual([1, 3], [
            event.sequence for event in self.ledger.read_events(session_id="a")
        ])
        self.assertEqual([3], [
            event.sequence
            for event in self.ledger.read_events(
                session_id="a", after_sequence=1, limit=1
            )
        ])
        with self.assertRaisesRegex(ValueError, "limit"):
            self.ledger.read_events(limit=0)


if __name__ == "__main__":
    unittest.main()
