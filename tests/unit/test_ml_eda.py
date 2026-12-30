import json

import pandas as pd
import pytest

from ml.eda import (
    analyze_dataset,
    main,
    write_deduplicated_dataset,
    write_jsonl_summary,
)
from scripts.generate_synthetic_data import FIELDS, generate_rows


def test_analyze_dataset_reports_quality_stats_and_leak_free_features():
    data = pd.DataFrame(generate_rows(12), columns=FIELDS)
    data.loc[1, "currency"] = None
    data = pd.concat([data, data.iloc[[0]]], ignore_index=True)

    summary = analyze_dataset(data)

    assert summary["schema_valid"] is True
    assert summary["row_count"] == 13
    assert summary["missing_values"]["total_cells"] == 1
    assert summary["missing_values"]["by_column"]["currency"] == 1
    assert summary["duplicate_rows"] == 1
    assert summary["duplicate_model_rows"] == 1
    assert summary["unique_model_rows"] == 12
    assert sum(summary["class_distribution"].values()) == 13
    assert sum(summary["model_class_distribution"].values()) == 12
    assert summary["numeric_summary"]["amount_cents"]["min"] == int(
        data["amount_cents"].min()
    )
    assert set(summary["numeric_summary"]["amount_cents"]["quantiles"]) == {
        "25%",
        "50%",
        "75%",
    }
    assert "label" not in summary["feature_columns"]
    assert "reason_code" not in summary["feature_columns"]
    assert "scenario_tag" not in summary["feature_columns"]
    assert summary["deduplication_columns"] == [
        *summary["feature_columns"],
        "label",
    ]


def test_analyze_dataset_rejects_schema_and_type_mismatches():
    missing_column = pd.DataFrame(generate_rows(2), columns=FIELDS).drop(
        columns=["scenario_tag"]
    )
    with pytest.raises(ValueError, match="schema"):
        analyze_dataset(missing_column)

    invalid_type = pd.DataFrame(generate_rows(2), columns=FIELDS)
    invalid_type["amount_cents"] = "not-an-integer"
    with pytest.raises(ValueError, match="invalid column types"):
        analyze_dataset(invalid_type)


def test_write_jsonl_summary_creates_one_compact_record(tmp_path):
    summary = analyze_dataset(pd.DataFrame(generate_rows(3), columns=FIELDS))
    output_path = tmp_path / "nested" / "eda_summary.jsonl"

    write_jsonl_summary(summary, output_path)

    contents = output_path.read_text(encoding="utf-8")
    lines = contents.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == summary


def test_deduplication_uses_features_and_label_not_scenario_metadata(tmp_path):
    original = pd.DataFrame(generate_rows(1), columns=FIELDS)
    alternate_metadata = original.copy()
    alternate_metadata["reason_code"] = "different_reason"
    alternate_metadata["scenario_tag"] = "different_scenario"
    data = pd.concat([original, alternate_metadata], ignore_index=True)
    output_path = tmp_path / "synthetic_transactions_deduplicated.csv"

    unique_rows = write_deduplicated_dataset(data, output_path)
    deduplicated = pd.read_csv(output_path)

    assert unique_rows == 1
    assert len(deduplicated) == 1
    assert list(deduplicated.columns) == [
        column
        for column in FIELDS
        if column not in ("reason_code", "scenario_tag")
    ]
    assert "reason_code" not in deduplicated.columns
    assert "scenario_tag" not in deduplicated.columns


def test_main_rejects_output_path_that_would_overwrite_input(tmp_path):
    input_path = tmp_path / "transactions.csv"
    pd.DataFrame(generate_rows(1), columns=FIELDS).to_csv(
        input_path,
        index=False,
    )

    with pytest.raises(SystemExit):
        main(
            [
                "--input",
                str(input_path),
                "--deduplicated-output",
                str(input_path),
            ]
        )
