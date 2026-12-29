import csv
import json

from scripts.generate_synthetic_data import FIELDS, generate_rows, write_outputs


def test_generate_rows_is_reproducible_and_covers_risk_scenarios():
    first = generate_rows(50)
    second = generate_rows(50)

    assert first == second
    assert len(first) == 50
    assert {row["label"] for row in first} == {
        "allow",
        "pending_review",
        "reject",
    }
    assert {row["scenario_tag"] for row in first} >= {
        "normal-verified-deposit",
        "normal-verified-transfer",
        "velocity-burst-review",
        "velocity-window-review",
        "high-value-review",
        "unverified-transfer-restricted",
        "under-review-withdrawal-restricted",
        "frozen-deposit-restricted",
        "verified-transfer-cap-breach",
        "verified-deposit-daily-cap-breach",
    }
    assert all(tuple(row) == FIELDS for row in first)


def test_labels_match_status_caps_velocity_and_high_value_cases():
    rows = generate_rows(50)
    labels_by_tag = {row["scenario_tag"]: row["label"] for row in rows}

    assert labels_by_tag["normal-verified-deposit"] == "allow"
    assert labels_by_tag["velocity-burst-review"] == "pending_review"
    assert labels_by_tag["velocity-window-review"] == "pending_review"
    assert labels_by_tag["high-value-review"] == "pending_review"
    assert labels_by_tag["unverified-transfer-restricted"] == "reject"
    assert labels_by_tag["under-review-withdrawal-restricted"] == "reject"
    assert labels_by_tag["frozen-deposit-restricted"] == "reject"
    assert labels_by_tag["verified-transfer-cap-breach"] == "reject"
    assert labels_by_tag["verified-deposit-daily-cap-breach"] == "reject"


def test_write_outputs_round_trips_csv_and_jsonl(tmp_path):
    rows = generate_rows(12)
    outputs = write_outputs(rows, tmp_path / "transactions", "both")

    with outputs[0].open(encoding="utf-8", newline="") as csv_file:
        csv_rows = list(csv.DictReader(csv_file))
    with outputs[1].open(encoding="utf-8") as jsonl_file:
        jsonl_rows = [json.loads(line) for line in jsonl_file]

    assert len(csv_rows) == len(jsonl_rows) == 12
    assert tuple(csv_rows[0]) == FIELDS
    assert jsonl_rows == rows
