# ECO Gaming Event Ledger

A Python 3.11+ append-only event ledger for game sessions. Events are validated,
stored in SQLite, and linked by SHA-256 digests so sequence edits and gaps are
detectable during integrity verification.

## Install

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

## Append and verify

```python
from eco_gaming_event_ledger import GamingEventLedger

ledger = GamingEventLedger("game-events.sqlite3")
event = ledger.append(
    "match_started",
    session_id="session-42",
    player_id="player-7",
    payload={"mode": "ranked", "map": "harbor"},
)
print(event.sequence, event.digest)
assert ledger.verify()
```

Event types use lowercase letters, digits, dots, underscores, and hyphens.
Session and event IDs must be non-empty; timestamps must include a timezone;
payloads must be JSON objects containing finite JSON values. Event rows cannot
be updated or deleted through the database. `read_events` supports session
filters and sequence-based pagination.

The CLI can append, read, and verify persisted events:

```powershell
eco-gaming-event-ledger --database game-events.sqlite3 append `
  --session-id session-42 --event-type match_started --payload '{"mode":"ranked"}'
eco-gaming-event-ledger --database game-events.sqlite3 verify
```

## Development checks

```powershell
ruff check .
python -m unittest discover -s tests -v
python -m compileall -q src tests
python -m build
```

## Architecture and hosted docs

See [`docs/architecture.md`](docs/architecture.md) for transaction, validation,
and hash-chain details. GitHub Pages publishes the content in `docs/`.
