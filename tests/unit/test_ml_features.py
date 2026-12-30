import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from ml.features import (
    CATEGORICAL_FEATURES,
    DERIVED_NUMERIC_FEATURES,
    LEAKED_COLUMNS,
    TARGET_COLUMN,
    add_derived_features,
    build_preprocessor,
    load_deduplicated_dataset,
)


def _sample_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "tx_type": "deposit",
                "currency": "CAD",
                "account_status": "verified",
                "is_high_value": False,
                "amount_cents": 5000,
                "rolling_24h_volume_cents": 0,
                "velocity_burst_count": 1,
                "velocity_window_count": 2,
                "burst_window_seconds": 60,
                "window_seconds": 3600,
                "label": "allow",
                "reason_code": "approved",
                "scenario_tag": "normal",
            },
            {
                "tx_type": "transfer",
                "currency": "USD",
                "account_status": "unverified",
                "is_high_value": True,
                "amount_cents": 250000,
                "rolling_24h_volume_cents": 100000,
                "velocity_burst_count": 4,
                "velocity_window_count": 10,
                "burst_window_seconds": 60,
                "window_seconds": 3600,
                "label": "reject",
                "reason_code": "transaction_cap_exceeded",
                "scenario_tag": "cap_breach",
            },
        ]
    )


def _csv_schema_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "tx_type": "deposit",
                "currency": "CAD",
                "account_status": "verified",
                "high_value": False,
                "amount_cents": 5000,
                "rolling_24h_volume_cents": 0,
                "recent_tx_count_burst": 1,
                "recent_tx_count_velocity": 2,
                "burst_window_seconds": 60,
                "velocity_window_seconds": 3600,
                "label": "allow",
                "reason_code": "approved",
                "scenario_tag": "normal",
            },
            {
                "tx_type": "transfer",
                "currency": "USD",
                "account_status": "unverified",
                "high_value": True,
                "amount_cents": 250000,
                "rolling_24h_volume_cents": 100000,
                "recent_tx_count_burst": 4,
                "recent_tx_count_velocity": 10,
                "burst_window_seconds": 60,
                "velocity_window_seconds": 3600,
                "label": "reject",
                "reason_code": "transaction_cap_exceeded",
                "scenario_tag": "cap_breach",
            },
        ]
    )


def test_derived_features_drop_leaks_and_match_specified_formulas():
    raw = _sample_df()

    transformed = add_derived_features(raw)

    for column in (*LEAKED_COLUMNS, TARGET_COLUMN):
        assert column not in transformed.columns
    assert list(transformed.columns[-len(DERIVED_NUMERIC_FEATURES) :]) == list(
        DERIVED_NUMERIC_FEATURES
    )
    assert transformed.loc[0, "daily_volume_after_tx"] == 5000
    assert transformed.loc[0, "amount_to_daily_volume_ratio"] == 5000
    assert transformed.loc[0, "burst_to_window_ratio"] == 1 / 3
    assert transformed.loc[0, "burst_tx_per_minute"] == 1
    assert transformed.loc[0, "window_tx_per_hour"] == 2
    assert transformed["is_high_value"].tolist() == [0, 1]


def test_csv_schema_is_normalized_to_same_features_as_live_schema():
    csv_features = add_derived_features(_csv_schema_frame())
    live_features = add_derived_features(_sample_df())

    pd.testing.assert_frame_equal(csv_features, live_features)


def test_zero_volume_rows_produce_finite_transformed_values():
    raw = _sample_df()
    raw.loc[0, "rolling_24h_volume_cents"] = 0

    transformed = add_derived_features(raw)

    assert transformed.loc[0, "amount_to_daily_volume_ratio"] == 5000
    assert np.isfinite(transformed.select_dtypes(include="number").to_numpy()).all()


def test_preprocessor_ignores_unknown_categories_with_stable_column_count():
    training = _csv_schema_frame()
    preprocessor = build_preprocessor(scale_numeric=True)
    transformed_training = preprocessor.fit_transform(training)

    unseen = _sample_df().iloc[[0]].copy()
    unseen["currency"] = "GBP"
    unseen["tx_type"] = "wire"
    unseen["account_status"] = "new_status"
    transformed_unseen = preprocessor.transform(unseen)

    assert transformed_unseen.shape[1] == transformed_training.shape[1]
    assert np.isfinite(transformed_unseen).all()


def test_preprocessor_output_works_with_logistic_and_random_forest():
    training = _csv_schema_frame()
    x = training.drop(columns=[TARGET_COLUMN, *LEAKED_COLUMNS])
    y = training[TARGET_COLUMN]

    for estimator, scale_numeric in (
        (LogisticRegression(max_iter=1000), True),
        (RandomForestClassifier(n_estimators=5, random_state=0), False),
    ):
        model = make_pipeline(
            build_preprocessor(scale_numeric=scale_numeric),
            estimator,
        )
        model.fit(x, y)
        assert model.predict(x).shape == (len(x),)


def test_loader_removes_target_and_leaked_metadata(tmp_path):
    csv_path = tmp_path / "synthetic_transactions_deduplicated.csv"
    _csv_schema_frame().to_csv(csv_path, index=False)

    features, labels = load_deduplicated_dataset(csv_path)

    assert TARGET_COLUMN not in features
    assert not set(LEAKED_COLUMNS).intersection(features.columns)
    assert labels.tolist() == ["allow", "reject"]
    assert set(CATEGORICAL_FEATURES).issubset(features.columns)
    assert {
        "high_value",
        "recent_tx_count_burst",
        "recent_tx_count_velocity",
        "velocity_window_seconds",
        "amount_cents",
        "rolling_24h_volume_cents",
    }.issubset(features.columns)
