"""Append and verify game-session events from the command line."""

import argparse
from dataclasses import asdict
import json

from . import GamingEventLedger


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="game-events.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)

    append = commands.add_parser("append", help="append one validated session event")
    append.add_argument("--session-id", required=True)
    append.add_argument("--event-type", required=True)
    append.add_argument("--event-id")
    append.add_argument("--player-id")
    append.add_argument("--payload", default="{}", help="JSON object")

    commands.add_parser("verify", help="verify the complete event chain")
    read = commands.add_parser("read", help="read events in append order")
    read.add_argument("--session-id")
    read.add_argument("--after-sequence", type=int, default=0)
    read.add_argument("--limit", type=int, default=100)

    args = parser.parse_args()
    ledger = GamingEventLedger(args.database)
    if args.command == "append":
        try:
            payload = json.loads(args.payload)
        except json.JSONDecodeError as error:
            parser.error(f"--payload must be valid JSON: {error}")
        if not isinstance(payload, dict):
            parser.error("--payload must be a JSON object")
        event = ledger.append(
            args.event_type,
            session_id=args.session_id,
            event_id=args.event_id,
            player_id=args.player_id,
            payload=payload,
        )
        print(json.dumps(asdict(event), indent=2, ensure_ascii=False))
    elif args.command == "verify":
        verified = ledger.verify()
        print(f"verified={str(verified).lower()}")
        if not verified:
            raise SystemExit(1)
    else:
        print(
            json.dumps(
                [asdict(event) for event in ledger.read_events(
                    session_id=args.session_id,
                    after_sequence=args.after_sequence,
                    limit=args.limit,
                )],
                indent=2,
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
