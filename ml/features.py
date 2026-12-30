"""Shared training and inference preprocessing for LedgerFlow risk models.

The training labels are synthetic, rule-derived outcomes that imitate Day 3
risk rules; they are not confirmed real-world fraud or chargeback labels.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler


TARGET_COLUMN = "label"
LEAKED_COLUMNS = ("reason_code", "scenario_tag")
LABEL_PROVENANCE = (
    "Synthetic labels are rule-derived outcomes imitating Day 3 risk rules, "
    "not confirmed real-world chargebacks."
)

CATEGORICAL_FEATURES = (
    "tx_type",
    "currency",
    "account_status",
)
BOOLEAN_FEATURES = ("is_high_value",)
BASE_NUMERIC_FEATURES = (
    "amount_cents",
    "rolling_24h_volume_cents",
    "velocity_burst_count",
    "velocity_window_count",
    "burst_window_seconds",
    "window_seconds",
)
DERIVED_NUMERIC_FEATURES = (
    "daily_volume_after_tx",
    "amount_to_daily_volume_ratio",
    "burst_to_window_ratio",
    "burst_tx_per_minute",
    "window_tx_per_hour",
)
ALL_NUMERIC_FEATURES = BASE_NUMERIC_FEATURES + DERIVED_NUMERIC_FEATURES
REQUIRED_INPUT_COLUMNS = (
    *CATEGORICAL_FEATURES,
    *BOOLEAN_FEATURES,
    *BASE_NUMERIC_FEATURES,
)

# The generated CSV uses these names; live inference can use the canonical names
# above. Both are normalized to one schema before any feature calculation.
INPUT_COLUMN_ALIASES = {
    "is_high_value": "high_value",
    "velocity_burst_count": "recent_tx_count_burst",
    "velocity_window_count": "recent_tx_count_velocity",
    "window_seconds": "velocity_window_seconds",
}

NONNEGATIVE_NUMERIC_FEATURES = (
    "amount_cents",
    "rolling_24h_volume_cents",
    "velocity_burst_count",
    "velocity_window_count",
)


def _normalize_input_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Drop leaked fields and normalize supported CSV aliases to model names."""
    out = df.drop(
        columns=[column for column in (TARGET_COLUMN, *LEAKED_COLUMNS) if column in df],
        errors="ignore",
    ).copy()

    for canonical, csv_name in INPUT_COLUMN_ALIASES.items():
        if canonical not in out.columns and csv_name in out.columns:
            out[canonical] = out[csv_name]

    missing = [column for column in REQUIRED_INPUT_COLUMNS if column not in out]
    if missing:
        raise ValueError(f"Missing required feature columns: {missing}")

    return out


def add_derived_features(df: pd.DataFrame) -> pd.DataFrame:
    """Compute stateless aggregate features after removing target/leak fields."""
    if not isinstance(df, pd.DataFrame):
        df = pd.DataFrame(df)

    out = _normalize_input_columns(df)

    out["is_high_value"] = out["is_high_value"].astype(int)
    for column in BASE_NUMERIC_FEATURES:
        out[column] = pd.to_numeric(out[column], errors="raise").astype(float)

    numeric_values = out[list(BASE_NUMERIC_FEATURES)].to_numpy(dtype=float)
    if not np.isfinite(numeric_values).all():
        raise ValueError("Numeric feature inputs must be finite.")
    if (out[list(NONNEGATIVE_NUMERIC_FEATURES)] < 0).any().any():
        raise ValueError("Amounts, volume, and transaction counts must be non-negative.")

    out["daily_volume_after_tx"] = (
        out["rolling_24h_volume_cents"] + out["amount_cents"]
    )
    out["amount_to_daily_volume_ratio"] = out["amount_cents"] / (
        out["rolling_24h_volume_cents"] + 1.0
    )
    out["burst_to_window_ratio"] = out["velocity_burst_count"] / (
        out["velocity_window_count"] + 1.0
    )
    burst_minutes = np.maximum(out["burst_window_seconds"] / 60.0, 1e-6)
    window_hours = np.maximum(out["window_seconds"] / 3600.0, 1e-6)
    out["burst_tx_per_minute"] = out["velocity_burst_count"] / burst_minutes
    out["window_tx_per_hour"] = out["velocity_window_count"] / window_hours

    return out.loc[:, list(REQUIRED_INPUT_COLUMNS + DERIVED_NUMERIC_FEATURES)]


def build_preprocessor(scale_numeric: bool = True) -> Pipeline:
    """Build the reusable transform for LogisticRegression or RandomForest.

    Set ``scale_numeric=True`` for LogisticRegression. RandomForest accepts
    either setting; ``False`` avoids unnecessary scaling for that estimator.
    """
    numeric_transformer = StandardScaler() if scale_numeric else "passthrough"
    column_transformer = ColumnTransformer(
        transformers=[
            ("num", numeric_transformer, ALL_NUMERIC_FEATURES),
            (
                "cat",
                OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                list(CATEGORICAL_FEATURES),
            ),
            ("bool", "passthrough", list(BOOLEAN_FEATURES)),
        ],
        remainder="drop",
    )

    return Pipeline(
        steps=[
            (
                "derive_features",
                FunctionTransformer(add_derived_features, validate=False),
            ),
            ("encode_and_scale", column_transformer),
        ]
    )


def load_deduplicated_dataset(
    csv_path: str | Path,
) -> tuple[pd.DataFrame, pd.Series]:
    """Load deduplicated synthetic rows as (X, y), excluding leaked metadata."""
    data = pd.read_csv(csv_path)
    if TARGET_COLUMN not in data.columns:
        raise ValueError(f"Expected target column '{TARGET_COLUMN}' in {csv_path}")

    y = data[TARGET_COLUMN].copy()
    features = data.drop(
        columns=[
            column
            for column in (TARGET_COLUMN, *LEAKED_COLUMNS)
            if column in data.columns
        ]
    )
    return features, y
