import csv
from pathlib import Path

import pytest

from backend.services.reconciliation_service import (
    EXTERNAL_FIELDS,
    create_compensating_entry,
    load_external_feed,
    reconcile_records,
)


def _internal(
    transaction_id="txn-1",
    amount_cents=1000,
    currency="CAD",
    status="posted",
):
    return {
        "transaction_id": transaction_id,
        "amount_cents": amount_cents,
        "currency": currency,
        "status": status,
    }


def _external(
    transaction_id="txn-1",
    amount_cents=1000,
    currency="CAD",
    status="posted",
    external_ref_id="ext-1",
):
    return {
        "transaction_id": transaction_id,
        "amount_cents": amount_cents,
        "currency": currency,
        "status": status,
        "external_ref_id": external_ref_id,
    }


def test_exact_match_and_empty_feed_summary():
    result = reconcile_records([_internal()], [_external()])

    assert result["matched_count"] == 1
    assert result["mismatch_count"] == 0
    assert result["mismatches"] == []
    assert result["net_diff_cents"] == 0
    assert reconcile_records([], [])["net_diff_cents"] == 0


@pytest.mark.parametrize(
    ("internal", "external", "mismatch_type", "expected_diff"),
    [
        (_internal(), _external(amount_cents=900), "amount_mismatch", -100),
        (
            _internal(currency="CAD"),
            _external(currency="USD"),
            "currency_mismatch",
            0,
        ),
        (
            _internal(status="posted"),
            _external(status="failed"),
            "status_mismatch",
            0,
        ),
    ],
)
def test_classifies_single_record_mismatches(
    internal, external, mismatch_type, expected_diff
):
    result = reconcile_records([internal], [external])

    assert result["matched_count"] == 0
    assert result["mismatch_count"] == 1
    mismatch = result["mismatches"][0]
    assert mismatch["mismatch_type"] == mismatch_type
    assert mismatch["status"] == "open"
    assert mismatch["diff_cents"] == expected_diff


def test_classifies_duplicate_and_missing_records():
    result = reconcile_records(
        [_internal("txn-1"), _internal("txn-2"), _internal("txn-3")],
        [
            _external("txn-1", external_ref_id="ext-1a"),
            _external("txn-1", external_ref_id="ext-1b"),
            _external("txn-3"),
            _external("txn-4"),
        ],
    )

    assert [item["mismatch_type"] for item in result["mismatches"]] == [
        "duplicate_settlement",
        "missing_external",
        "missing_internal",
    ]
    assert result["mismatch_count"] == 3
    assert result["matched_count"] == 1
    assert result["mismatches"][0]["external_ref_id"] == "ext-1b"


def test_classifies_duplicate_external_only_settlements_as_duplicates():
    result = reconcile_records(
        [],
        [
            _external("txn-1", external_ref_id="ext-1a"),
            _external("txn-1", external_ref_id="ext-1b"),
        ],
    )

    assert result["mismatch_count"] == 1
    assert {
        item["mismatch_type"] for item in result["mismatches"]
    } == {"duplicate_settlement"}


def test_generated_feed_reconciles_with_expected_sample_totals():
    project_root = Path(__file__).resolve().parents[2]
    external = load_external_feed(project_root / "data" / "external_settlements.csv")
    internal = [
        _internal("txn-001", 12500),
        _internal("txn-002", 4999),
        _internal("txn-003", 2500),
        _internal("txn-004", 7500, currency="USD"),
        _internal("txn-005", 2000),
        _internal("txn-006", 8100),
        _internal("txn-007", 1000, currency="EUR"),
    ]

    result = reconcile_records(internal, external)

    assert result["matched_count"] == 3
    assert result["mismatch_count"] == 5
    assert result["total_internal_cents"] == 38599
    assert result["total_external_cents"] == 50898
    assert result["net_diff_cents"] == 12299
    assert {item["mismatch_type"] for item in result["mismatches"]} == {
        "amount_mismatch",
        "status_mismatch",
        "duplicate_settlement",
        "missing_external",
        "missing_internal",
    }


def test_load_external_feed_normalizes_and_validates_csv(tmp_path):
    path = tmp_path / "settlements.csv"
    with path.open("w", encoding="utf-8", newline="") as feed_file:
        writer = csv.DictWriter(feed_file, fieldnames=EXTERNAL_FIELDS)
        writer.writeheader()
        writer.writerow(
            {
                "external_ref_id": "ext-1",
                "transaction_id": "txn-1",
                "amount_cents": "1000",
                "currency": "CAD",
                "status": "posted",
                "settled_at": "2025-01-15T10:00:00Z",
            }
        )

    rows = load_external_feed(path)
    assert rows[0]["amount_cents"] == 1000
    assert len(rows) == 1

    path.write_text("external_ref_id,transaction_id\next-1,txn-1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing fields"):
        load_external_feed(path)


def test_compensating_entry_reconciles_amount_and_keeps_original_unchanged():
    original = _internal(amount_cents=1000)
    mismatch = reconcile_records([original], [_external(amount_cents=900)])[
        "mismatches"
    ][0]

    entry = create_compensating_entry(
        mismatch,
        actor="operator-1",
        reason="Processor settlement confirmed",
    )

    assert original["amount_cents"] == 1000
    assert original["amount_cents"] + entry["amount_cents"] == 900
    assert entry["entry_type"] == "compensating"
    assert entry["reference_transaction_id"] == "txn-1"
    assert entry["currency"] == "CAD"
    assert mismatch["status"] == "resolved"
    assert mismatch["compensating_entry_id"] == entry["id"]
    assert entry["audit_event"] == {
        "action": "reconciliation.compensating_entry_created",
        "transaction_id": "txn-1",
        "mismatch_type": "amount_mismatch",
        "actor": "operator-1",
        "amount_cents": -100,
        "reason": "Processor settlement confirmed",
        "created_at": entry["created_at"],
    }


def test_compensating_entry_is_idempotent_for_same_mismatch():
    mismatch = reconcile_records(
        [_internal()], [_external(amount_cents=900)]
    )["mismatches"][0]
    entries = []

    first = create_compensating_entry(mismatch, "operator-1", "Verified", entries)
    second = create_compensating_entry(mismatch, "operator-1", "Verified", entries)

    assert first is second
    assert len(entries) == 1


@pytest.mark.parametrize(
    ("mismatch_type", "expected_currency", "actual_currency"),
    [
        ("currency_mismatch", "CAD", "USD"),
        ("matched", "CAD", "CAD"),
    ],
)
def test_unsupported_mismatches_cannot_be_auto_compensated(
    mismatch_type, expected_currency, actual_currency
):
    mismatch = {
        "transaction_id": "txn-1",
        "mismatch_type": mismatch_type,
        "diff_cents": 100,
        "expected_currency": expected_currency,
        "actual_currency": actual_currency,
        "status": "open",
    }

    with pytest.raises(ValueError):
        create_compensating_entry(mismatch, "operator-1", "Manual review")

    assert mismatch["status"] == "open"
