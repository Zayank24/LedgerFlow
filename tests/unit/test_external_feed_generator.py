import csv

from scripts.generate_external_feed import (
    FIELDS,
    MISSING_EXTERNAL_TRANSACTION_ID,
    generate_rows,
    write_output,
)


def test_generated_feed_is_deterministic_and_has_expected_schema():
    rows = generate_rows()

    assert rows == generate_rows()
    assert len(rows) == 8
    assert all(tuple(row) == FIELDS for row in rows)
    assert all(row["amount_cents"] > 0 for row in rows)
    assert all(row["currency"] in {"CAD", "USD", "EUR"} for row in rows)
    assert MISSING_EXTERNAL_TRANSACTION_ID not in {
        row["transaction_id"] for row in rows
    }


def test_generated_feed_contains_reconciliation_discrepancies():
    rows = generate_rows()
    by_transaction = {}
    for row in rows:
        by_transaction.setdefault(row["transaction_id"], []).append(row)

    assert by_transaction["txn-003"][0]["amount_cents"] == 2499
    assert by_transaction["txn-004"][0]["status"] == "failed"
    assert len(by_transaction["txn-006"]) == 2
    assert "txn-008" in by_transaction


def test_write_output_round_trips_csv_in_schema_order(tmp_path):
    output_path = write_output(generate_rows(), tmp_path / "external_settlements.csv")

    with output_path.open(encoding="utf-8", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        rows = list(reader)

    assert tuple(reader.fieldnames) == FIELDS
    assert len(rows) == 8
    assert rows[0]["external_ref_id"] == "ext-001"
