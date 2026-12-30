"""Validate and summarize the generated synthetic transaction dataset.

Run from the repository root with:
    python -m ml.eda

The CSV is left unchanged. A compact JSONL summary is written beside it.
"""

import argparse
import json
from pathlib import Path
from typing import Sequence, TypedDict

import pandas as pd
from pandas.api.types import is_bool_dtype, is_integer_dtype, is_string_dtype

from scripts.generate_synthetic_data import FIELDS


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = PROJECT_ROOT / "ml" / "synthetic_transactions.csv"
DEFAULT_OUTPUT = PROJECT_ROOT / "ml" / "eda_summary.jsonl"
DEFAULT_DEDUPLICATED_OUTPUT = PROJECT_ROOT / "ml" / "synthetic_transactions_deduplicated.csv"

TARGET_COLUMN = "label"
LEAKED_COLUMNS = ("reason_code", "scenario_tag")
EXPECTED_LABELS = ("allow", "pending_review", "reject")
FEATURE_COLUMNS = tuple(
    column for column in FIELDS if column not in (*LEAKED_COLUMNS, TARGET_COLUMN)
)
NUMERIC_COLUMNS = (
    "amount_cents",
    "rolling_24h_volume_cents",
    "recent_tx_count_burst",
    "recent_tx_count_velocity",
    "burst_window_seconds",
    "velocity_window_seconds",
)
BOOLEAN_COLUMNS = ("high_value",)
STRING_COLUMNS = tuple(
    column
    for column in FIELDS
    if column not in NUMERIC_COLUMNS and column not in BOOLEAN_COLUMNS
)


class MissingValues(TypedDict):
    total_cells: int
    by_column: dict[str, int]


class NumericStats(TypedDict):
    min: int
    max: int
    mean: float
    quantiles: dict[str, float]


class EdaSummary(TypedDict):
    schema_valid: bool
    row_count: int
    column_count: int
    data_types: dict[str, str]
    missing_values: MissingValues
    duplicate_rows: int
    duplicate_model_rows: int
    unique_model_rows: int
    class_distribution: dict[str, int]
    model_class_distribution: dict[str, int]
    numeric_summary: dict[str, NumericStats]
    target_column: str
    excluded_from_features: list[str]
    feature_columns: list[str]
    deduplication_columns: list[str]


def _validate_schema(data: pd.DataFrame) -> None:
    actual_columns = tuple(data.columns)
    duplicate_columns = data.columns[data.columns.duplicated()].tolist()
    if actual_columns != FIELDS or duplicate_columns:
        missing = [column for column in FIELDS if column not in actual_columns]
        unexpected = [column for column in actual_columns if column not in FIELDS]
        expected_present_order = tuple(
            column for column in FIELDS if column in actual_columns
        )
        order_mismatch = actual_columns != expected_present_order
        raise ValueError(
            "Dataset schema does not match the generator fields "
            f"(missing={missing}, unexpected={unexpected}, "
            f"duplicate_columns={duplicate_columns}, order_mismatch={order_mismatch})."
        )

    invalid_types: dict[str, str] = {}
    for column in NUMERIC_COLUMNS:
        if not is_integer_dtype(data[column].dtype):
            invalid_types[column] = f"expected integer, got {data[column].dtype}"
    for column in BOOLEAN_COLUMNS:
        if not is_bool_dtype(data[column].dtype):
            invalid_types[column] = f"expected boolean, got {data[column].dtype}"
    for column in STRING_COLUMNS:
        if not is_string_dtype(data[column].dtype):
            invalid_types[column] = f"expected string, got {data[column].dtype}"
    if invalid_types:
        raise ValueError(f"Dataset contains invalid column types: {invalid_types}")

    observed_labels = set(data[TARGET_COLUMN].dropna().unique())
    unexpected_labels = sorted(observed_labels - set(EXPECTED_LABELS))
    if unexpected_labels:
        raise ValueError(f"Dataset contains unexpected labels: {unexpected_labels}")


def analyze_dataset(data: pd.DataFrame) -> EdaSummary:
    """Validate a dataset and return JSON-serializable quality and EDA metrics."""
    if data.empty:
        raise ValueError("Dataset must contain at least one row.")
    _validate_schema(data)

    missing_by_column = {
        column: int(count) for column, count in data.isna().sum().items()
    }
    def class_distribution(frame: pd.DataFrame) -> dict[str, int]:
        counts = frame[TARGET_COLUMN].value_counts(dropna=False)
        distribution = {label: int(counts.get(label, 0)) for label in EXPECTED_LABELS}
        missing_labels = int(frame[TARGET_COLUMN].isna().sum())
        if missing_labels:
            distribution["<missing>"] = missing_labels
        return distribution

    numeric_summary: dict[str, NumericStats] = {}
    for column in NUMERIC_COLUMNS:
        values = data[column]
        quantiles = values.quantile([0.25, 0.5, 0.75])
        numeric_summary[column] = {
            "min": int(values.min()),
            "max": int(values.max()),
            "mean": round(float(values.mean()), 2),
            "quantiles": {
                "25%": float(quantiles.loc[0.25]),
                "50%": float(quantiles.loc[0.5]),
                "75%": float(quantiles.loc[0.75]),
            },
        }

    feature_columns = list(FEATURE_COLUMNS)
    if TARGET_COLUMN in feature_columns or set(LEAKED_COLUMNS).intersection(
        feature_columns
    ):
        raise RuntimeError("Target or leaked columns remain in the feature list.")

    modeling_data = deduplicate_for_modeling(data)
    deduplication_columns = [*feature_columns, TARGET_COLUMN]
    return {
        "schema_valid": True,
        "row_count": int(len(data)),
        "column_count": int(len(data.columns)),
        "data_types": {column: str(dtype) for column, dtype in data.dtypes.items()},
        "missing_values": {
            "total_cells": int(sum(missing_by_column.values())),
            "by_column": missing_by_column,
        },
        "duplicate_rows": int(data.duplicated().sum()),
        "duplicate_model_rows": int(len(data) - len(modeling_data)),
        "unique_model_rows": int(len(modeling_data)),
        "class_distribution": class_distribution(data),
        "model_class_distribution": class_distribution(modeling_data),
        "numeric_summary": numeric_summary,
        "target_column": TARGET_COLUMN,
        "excluded_from_features": [TARGET_COLUMN, *LEAKED_COLUMNS],
        "feature_columns": feature_columns,
        "deduplication_columns": deduplication_columns,
    }


def deduplicate_for_modeling(data: pd.DataFrame) -> pd.DataFrame:
    """Keep one row per exact feature-plus-label pattern, omitting leak columns."""
    if data.empty:
        raise ValueError("Dataset must contain at least one row.")
    _validate_schema(data)

    modeling_columns = [*FEATURE_COLUMNS, TARGET_COLUMN]
    return (
        data.loc[:, modeling_columns]
        .drop_duplicates(subset=modeling_columns, keep="first")
        .reset_index(drop=True)
    )


def write_deduplicated_dataset(data: pd.DataFrame, output_path: Path) -> int:
    """Write pre-split modeling data and return its unique row count."""
    modeling_data = deduplicate_for_modeling(data)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    modeling_data.to_csv(output_path, index=False)
    return len(modeling_data)


def write_jsonl_summary(summary: EdaSummary, output_path: Path) -> None:
    """Write one compact JSONL record, creating its parent directory if needed."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as output_file:
        json.dump(summary, output_file, separators=(",", ":"), sort_keys=True)
        output_file.write("\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="CSV file to analyze (default: ml/synthetic_transactions.csv)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="JSONL summary path (default: ml/eda_summary.jsonl)",
    )
    parser.add_argument(
        "--deduplicated-output",
        type=Path,
        default=DEFAULT_DEDUPLICATED_OUTPUT,
        help=(
            "pre-split modeling CSV path "
            "(default: ml/synthetic_transactions_deduplicated.csv)"
        ),
    )
    args = parser.parse_args(argv)

    input_path = args.input.resolve()
    output_paths = {
        args.output.resolve(),
        args.deduplicated_output.resolve(),
    }
    if input_path in output_paths or len(output_paths) < 2:
        parser.error("Input and output paths must be distinct.")

    data = pd.read_csv(args.input)
    summary = analyze_dataset(data)
    unique_rows = write_deduplicated_dataset(data, args.deduplicated_output)
    write_jsonl_summary(summary, args.output)

    print(f"Rows: {summary['row_count']}")
    print(f"Schema: valid ({summary['column_count']} columns)")
    print("Data types:")
    for column, dtype in summary["data_types"].items():
        print(f"  {column}: {dtype}")
    missing = summary["missing_values"]
    print(f"Missing values: {missing['total_cells']}")
    print(f"Duplicate rows: {summary['duplicate_rows']}")
    print(
        f"Repeated feature+label rows: {summary['duplicate_model_rows']}; "
        f"unique model rows: {unique_rows}"
    )
    print("Class distribution (raw):")
    for label, count in summary["class_distribution"].items():
        percentage = count / summary["row_count"] * 100
        print(f"  {label}: {count} ({percentage:.1f}%)")
    print("Class distribution (deduplicated modeling data):")
    for label, count in summary["model_class_distribution"].items():
        percentage = count / summary["unique_model_rows"] * 100
        print(f"  {label}: {count} ({percentage:.1f}%)")
    print("Numeric summary (min, max, mean, q25, q50, q75):")
    for column, stats in summary["numeric_summary"].items():
        quantiles = stats["quantiles"]
        print(
            f"  {column}: {stats['min']}, {stats['max']}, {stats['mean']}, "
            f"{quantiles['25%']}, {quantiles['50%']}, {quantiles['75%']}"
        )
    print(f"Excluded from features: {', '.join(summary['excluded_from_features'])}")
    print(
        f"Feature columns ({len(summary['feature_columns'])}): "
        f"{', '.join(summary['feature_columns'])}"
    )
    print(f"Deduplicated modeling CSV written to {args.deduplicated_output}")
    print(f"JSONL summary written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
