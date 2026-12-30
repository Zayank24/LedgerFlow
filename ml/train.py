"""Train, compare, and export the synthetic LedgerFlow risk models.

Run from the repository root with:
    python -m ml.train

The training labels are synthetic, Day 3 rule-derived outcomes, not confirmed
real-world fraud or chargeback labels.
"""

import argparse
import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    f1_score,
    log_loss,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

from ml.features import (
    LABEL_PROVENANCE,
    TARGET_COLUMN,
    build_preprocessor,
    load_deduplicated_dataset,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = PROJECT_ROOT / "ml" / "synthetic_transactions_deduplicated.csv"
DEFAULT_MODEL = PROJECT_ROOT / "ml" / "artifacts" / "risk_model.joblib"
DEFAULT_METADATA = PROJECT_ROOT / "ml" / "artifacts" / "model_metadata.json"
SPLIT_SEED = 42
TEST_SIZE = 0.2
CLASS_ORDER = ("allow", "pending_review", "reject")
EXPECTED_DATASET_ROWS = 631
EXPECTED_CLASS_COUNTS = {
    "allow": 231,
    "pending_review": 157,
    "reject": 243,
}
FRAUD_SCORE_FORMULA = '1.0 - P("allow")'


def _validate_dataset(features: pd.DataFrame, labels: pd.Series) -> None:
    if len(features) != EXPECTED_DATASET_ROWS:
        raise ValueError(
            f"Expected {EXPECTED_DATASET_ROWS} deduplicated rows, got {len(features)}."
        )
    observed_counts = labels.value_counts().to_dict()
    if observed_counts != EXPECTED_CLASS_COUNTS:
        raise ValueError(
            "Dataset class counts do not match the expected deduplicated data: "
            f"{observed_counts}"
        )
    if tuple(sorted(labels.unique())) != tuple(sorted(CLASS_ORDER)):
        raise ValueError(f"Dataset must contain exactly these classes: {CLASS_ORDER}")


def _build_model_pipelines() -> dict[str, Pipeline]:
    return {
        "logistic_regression": Pipeline(
            steps=[
                ("preprocessor", build_preprocessor(scale_numeric=True)),
                (
                    "classifier",
                    LogisticRegression(
                        max_iter=1000,
                        class_weight="balanced",
                        random_state=SPLIT_SEED,
                    ),
                ),
            ]
        ),
        "random_forest": Pipeline(
            steps=[
                ("preprocessor", build_preprocessor(scale_numeric=False)),
                (
                    "classifier",
                    RandomForestClassifier(
                        n_estimators=200,
                        class_weight="balanced",
                        random_state=SPLIT_SEED,
                    ),
                ),
            ]
        ),
    }


def _evaluate_model(
    model: Pipeline,
    x_test: pd.DataFrame,
    y_test: pd.Series,
) -> dict[str, Any]:
    predicted_labels = model.predict(x_test)
    probabilities = model.predict_proba(x_test)
    classifier = model.named_steps["classifier"]
    class_order = [str(label) for label in classifier.classes_]

    if class_order != list(CLASS_ORDER):
        raise ValueError(
            f"Fitted model class order {class_order} does not match {CLASS_ORDER}."
        )

    fraud_probability_index = class_order.index("allow")
    fraud_scores = 1.0 - probabilities[:, fraud_probability_index]
    fraud_scores_in_range = bool(
        np.isfinite(fraud_scores).all()
        and (fraud_scores >= 0.0).all()
        and (fraud_scores <= 1.0).all()
    )
    if not fraud_scores_in_range:
        raise ValueError("Derived fraud scores are not finite values in [0.0, 1.0].")

    return {
        "class_order": class_order,
        "classification_report": classification_report(
            y_test,
            predicted_labels,
            labels=list(CLASS_ORDER),
            output_dict=True,
            zero_division=0,
        ),
        "macro_f1": float(
            f1_score(
                y_test,
                predicted_labels,
                labels=list(CLASS_ORDER),
                average="macro",
                zero_division=0,
            )
        ),
        "confusion_matrix": confusion_matrix(
            y_test,
            predicted_labels,
            labels=list(CLASS_ORDER),
        ).tolist(),
        "roc_auc_ovr_macro": float(
            roc_auc_score(
                y_test,
                probabilities,
                labels=class_order,
                multi_class="ovr",
                average="macro",
            )
        ),
        "log_loss": float(log_loss(y_test, probabilities, labels=class_order)),
        "fraud_score_validation": {
            "formula": FRAUD_SCORE_FORMULA,
            "all_within_0_1": fraud_scores_in_range,
            "minimum": float(fraud_scores.min()),
            "maximum": float(fraud_scores.max()),
        },
        "test_sample_count": int(len(y_test)),
    }


def train_and_compare(
    features: pd.DataFrame,
    labels: pd.Series,
) -> tuple[dict[str, Pipeline], dict[str, dict[str, Any]], dict[str, int]]:
    """Fit both candidates on one training split and evaluate the shared test set."""
    _validate_dataset(features, labels)
    x_train, x_test, y_train, y_test = train_test_split(
        features,
        labels,
        test_size=TEST_SIZE,
        stratify=labels,
        random_state=SPLIT_SEED,
    )

    models = _build_model_pipelines()
    metrics: dict[str, dict[str, Any]] = {}
    for model_name, model in models.items():
        model.fit(x_train, y_train)
        metrics[model_name] = _evaluate_model(model, x_test, y_test)

    split_rows = {
        "train": int(len(x_train)),
        "test": int(len(x_test)),
    }
    return models, metrics, split_rows


def _select_winner(metrics: dict[str, dict[str, Any]]) -> str:
    """Rank by macro F1, then ROC-AUC, then lower log loss."""
    return max(
        metrics,
        key=lambda name: (
            metrics[name]["macro_f1"],
            metrics[name]["roc_auc_ovr_macro"],
            -metrics[name]["log_loss"],
        ),
    )


def _top_random_forest_features(model: Pipeline) -> list[dict[str, Any]]:
    classifier = model.named_steps["classifier"]
    preprocessor = model.named_steps["preprocessor"].named_steps["encode_and_scale"]
    names = preprocessor.get_feature_names_out()
    importances = classifier.feature_importances_
    indices = np.argsort(importances)[::-1][:10]
    return [
        {"feature": str(names[index]), "importance": float(importances[index])}
        for index in indices
    ]


def train_and_export(
    dataset_path: str | Path = DEFAULT_DATASET,
    model_path: str | Path = DEFAULT_MODEL,
    metadata_path: str | Path = DEFAULT_METADATA,
) -> dict[str, Any]:
    """Train and evaluate the models, then export the selected pipeline and metadata."""
    resolved_model_path = Path(model_path).resolve()
    resolved_metadata_path = Path(metadata_path).resolve()
    if resolved_model_path == resolved_metadata_path:
        raise ValueError("Model and metadata output paths must be different.")

    features, labels = load_deduplicated_dataset(dataset_path)
    _validate_dataset(features, labels)
    models, metrics, split_rows = train_and_compare(features, labels)
    winning_model_name = _select_winner(metrics)
    winning_model = models[winning_model_name]

    resolved_model_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_metadata_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(winning_model, resolved_model_path)

    metadata: dict[str, Any] = {
        "model_name": winning_model_name,
        "class_order": [
            str(label)
            for label in winning_model.named_steps["classifier"].classes_
        ],
        "dataset_row_count": int(len(features)),
        "dataset_class_counts": {
            label: int(count) for label, count in labels.value_counts().items()
        },
        "split_seed": SPLIT_SEED,
        "test_size": TEST_SIZE,
        "split_row_counts": split_rows,
        "selection_criterion": (
            "Highest test macro F1; ties are broken by higher macro OVR ROC-AUC, "
            "then lower log loss."
        ),
        "metrics": metrics,
        "fraud_score_formula": FRAUD_SCORE_FORMULA,
        "label_provenance": LABEL_PROVENANCE,
    }
    if "random_forest" in models:
        metadata["random_forest_top_features"] = _top_random_forest_features(
            models["random_forest"]
        )

    with resolved_metadata_path.open("w", encoding="utf-8", newline="\n") as output_file:
        json.dump(metadata, output_file, indent=2, sort_keys=True)
        output_file.write("\n")

    print(f"Dataset rows: {len(features)}")
    print(f"Split rows: train={split_rows['train']}, test={split_rows['test']}")
    for model_name, model_metrics in metrics.items():
        print(
            f"{model_name}: macro_f1={model_metrics['macro_f1']:.4f}, "
            f"roc_auc_ovr_macro={model_metrics['roc_auc_ovr_macro']:.4f}, "
            f"log_loss={model_metrics['log_loss']:.4f}"
        )
        print(
            "  per-class precision / recall / F1: "
            + ", ".join(
                f"{label}={model_metrics['classification_report'][label]['precision']:.3f}/"
                f"{model_metrics['classification_report'][label]['recall']:.3f}/"
                f"{model_metrics['classification_report'][label]['f1-score']:.3f}"
                for label in CLASS_ORDER
            )
        )
        print(f"  confusion matrix: {model_metrics['confusion_matrix']}")
        fraud_validation = model_metrics["fraud_score_validation"]
        print(
            f"  fraud_score range: [{fraud_validation['minimum']:.4f}, "
            f"{fraud_validation['maximum']:.4f}] "
            f"(valid={fraud_validation['all_within_0_1']})"
        )

    print(f"Selected model: {winning_model_name}")
    print(f"Saved pipeline: {resolved_model_path}")
    print(f"Saved metadata: {resolved_metadata_path}")
    return metadata


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="deduplicated CSV path",
    )
    parser.add_argument(
        "--model-output",
        type=Path,
        default=DEFAULT_MODEL,
        help="joblib pipeline output path",
    )
    parser.add_argument(
        "--metadata-output",
        type=Path,
        default=DEFAULT_METADATA,
        help="JSON metadata output path",
    )
    args = parser.parse_args(argv)
    train_and_export(args.dataset, args.model_output, args.metadata_output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
