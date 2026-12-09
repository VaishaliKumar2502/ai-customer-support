"""Record a human-resolved uncertain send. Does not send or modify Gmail."""

import argparse

from app import db


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("incoming_message_id")
    parser.add_argument(
        "--note", required=True, help="Brief non-sensitive operator note"
    )
    parser.add_argument(
        "--confirm-manual-handling",
        action="store_true",
        required=True,
        help="Confirm all pollers are stopped and the case was independently handled",
    )
    args = parser.parse_args()
    if not db.close_delivery_review(args.incoming_message_id, args.note):
        raise SystemExit("No open delivery review matched. No change made.")
    print("Review closed; no send authorized and no delivery success asserted.")


if __name__ == "__main__":
    main()
