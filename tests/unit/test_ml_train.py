import json

import joblib
import numpy as np
import pandas as pd

from ml.eda import deduplicate_for_modeling
from ml.features import LEAKED_COLUMNS, load_deduplicated_dataset
from ml.train import (
    CLASS_ORDER,
    EXPECTED_CLASS_COUNTS,
    EXPECTED_DATASET_ROWS,
    SPLIT_SEED,
    train_and_export,
)
from scripts.generate_synthetic_data import FIELDS, generate_rows


def test_training_exports_reusable_pipeline_and_metadata(tmp_path):
    generated = pd.DataFrame(generate_rows(1000), columns=FIELDS)
    deduplicated = deduplicate_for_modeling(generated)
    dataset_path = tmp_path / "synthetic_transactions_deduplicated.csv"
    deduplicated.to_csv(dataset_path, index=False)
    model_path = tmp_path / "artifacts" / "risk_model.joblib"
    metadata_path = tmp_path / "artifacts" / "model_metadata.json"

    metadata = train_and_export(dataset_path, model_path, metadata_path)

    assert model_path.exists()
    assert metadata_path.exists()
    assert metadata["dataset_row_count"] == EXPECTED_DATASET_ROWS
    assert metadata["dataset_class_counts"] == EXPECTED_CLASS_COUNTS
    assert metadata["split_seed"] == SPLIT_SEED
    assert metadata["split_row_counts"] == {"train": 504, "test": 127}
    assert metadata["class_order"] == list(CLASS_ORDER)
    assert "rule-derived" in metadata["label_provenance"]

    loaded_model = joblib.load(model_path)
    features, _ = load_deduplicated_dataset(dataset_path)
    probabilities = loaded_model.predict_proba(features.iloc[[0]])
    assert probabilities.shape == (1, len(CLASS_ORDER))
    assert np.isfinite(probabilities).all()
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    assert not set(LEAKED_COLUMNS).intersection(features.columns)

    saved_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert saved_metadata == metadata
    assert set(metadata["metrics"]) == {"logistic_regression", "random_forest"}
    for model_metrics in metadata["metrics"].values():
        assert model_metrics["confusion_matrix"]
        assert model_metrics["roc_auc_ovr_macro"] >= 0.0
        assert model_metrics["log_loss"] >= 0.0
        assert model_metrics["fraud_score_validation"]["all_within_0_1"] is True
        assert set(model_metrics["classification_report"]).issuperset(
            (*CLASS_ORDER, "macro avg")
        )
