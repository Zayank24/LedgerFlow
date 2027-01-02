"""Generate a deterministic simulated external settlement feed.

Run from the repository root with:
    python -m scripts.generate_external_feed

The default CSV is written to ``data/external_settlements.csv``. Transaction
``txn-005`` is intentionally absent from the external feed; it represents a
settlement present only in the internal ledger.
"""

import argparse
import csv
from pathlib import Path
from typing import Sequence


FIELDS = (
    "external_ref_id",
    "transaction_id",
    "amount_cents",
    "currency",
    "status",
    "settled_at",
)

MISSING_EXTERNAL_TRANSACTION_ID = "txn-005"


def generate_rows() -> list[dict[str, str | int]]:
    """Return a stable sample containing matches and reconciliation anomalies."""
    records: tuple[tuple[str, str, int, str, str, str], ...] = (
        ("ext-001", "txn-001", 12500, "CAD", "posted", "2025-01-15T10:00:00Z"),
        ("ext-002", "txn-002", 4999, "CAD", "posted", "2025-01-15T10:05:00Z"),
        # txn-003 differs from its internal amount of 2500 cents.
        ("ext-003", "txn-003", 2499, "CAD", "posted", "2025-01-15T10:10:00Z"),
        # txn-004 is posted internally but failed in the external feed.
        ("ext-004", "txn-004", 7500, "USD", "failed", "2025-01-15T10:15:00Z"),
        # txn-005 is intentionally omitted (missing_external).
        ("ext-006-a", "txn-006", 8100, "CAD", "posted", "2025-01-15T10:25:00Z"),
        ("ext-006-b", "txn-006", 8100, "CAD", "posted", "2025-01-15T10:26:00Z"),
        ("ext-007", "txn-007", 1000, "EUR", "posted", "2025-01-15T10:30:00Z"),
        # txn-008 has no corresponding internal transaction (missing_internal).
        ("ext-008", "txn-008", 6200, "CAD", "posted", "2025-01-15T10:35:00Z"),
    )
    return [
        dict(zip(FIELDS, record))
        for record in records
    ]


def write_output(rows: Sequence[dict[str, str | int]], output_path: Path) -> Path:
    """Write rows as CSV with the feed's stable field order."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return output_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data") / "external_settlements.csv",
        help="output CSV path (default: data/external_settlements.csv)",
    )
    args = parser.parse_args(argv)

    rows = generate_rows()
    output_path = write_output(rows, args.output)
    print(f"Wrote {len(rows)} rows to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
