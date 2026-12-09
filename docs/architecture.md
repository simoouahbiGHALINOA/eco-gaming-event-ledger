# Architecture: Gaming Event Ledger

## Write path

`GamingEventLedger.append` validates the event type, identifiers, timezone-aware
timestamp, and JSON payload before opening a write transaction. `BEGIN
IMMEDIATE` serializes writers while the next sequence and prior digest are
selected. A canonical representation of the event, previous digest, and
sequence is SHA-256 hashed and committed with the event row.

## Storage and integrity

SQLite stores one row per event with a monotonically increasing sequence,
unique event ID, session/player metadata, canonical JSON payload, prior digest,
and digest. Database triggers reject updates and deletes. An index supports
session-scoped reads. Each connection waits up to five seconds for concurrent
writers.

`verify()` runs SQLite's integrity check, requires a contiguous sequence from
one, checks every previous-digest link, validates canonical payload encoding,
and recomputes each digest. This is tamper evidence, not an external
cryptographic anchor: an administrator able to rewrite the whole database and
recompute every digest can replace the chain. Export or externally anchor
terminal digests when stronger audit guarantees are required.

## Boundaries

The package provides local durable storage, not matchmaking, game-server
integration, identity, authorization, retention policy, or replication.
