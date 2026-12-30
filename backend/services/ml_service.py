"""Lazy inference helper for the exported Day 4 transaction-risk model."""

from __future__ import annotations

from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_PATH = PROJECT_ROOT / "ml" / "artifacts" / "risk_model.joblib"
MODEL_PATH_ENV = "LEDGERFLOW_ML_MODEL_PATH"
EXPECTED_CLASSES = ("allow", "pending_review", "reject")


def _configured_model_path() -> str:
    configured_path = os.environ.get(MODEL_PATH_ENV)
    model_path = Path(configured_path).expanduser() if configured_path else DEFAULT_MODEL_PATH
    return str(model_path.resolve())


def _infer_model_name(model: Any) -> str:
    classifier = model
    if hasattr(model, "named_steps"):
        classifier = model.named_steps.get("classifier", model)
    return re.sub(r"(?<!^)(?=[A-Z])", "_", type(classifier).__name__).lower()


@lru_cache(maxsize=1)
def _load_model(model_path: str) -> tuple[Any, str]:
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Risk model not found at {path}. Train/export it first with "
            "`python -m ml.train`."
        )

    try:
        import joblib
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "ML dependencies are missing; install them with "
            "`python -m pip install -r requirements-ml.txt`."
        ) from exc

    model = joblib.load(path)
    model_name = _infer_model_name(model)
    metadata_path = path.parent / "model_metadata.json"
    if metadata_path.is_file():
        try:
            with metadata_path.open(encoding="utf-8") as metadata_file:
                metadata = json.load(metadata_file)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid model metadata JSON at {metadata_path}.") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Model metadata at {metadata_path} must be a JSON object.")
        stored_model_name = metadata.get("model_name")
        if stored_model_name is not None:
            if not isinstance(stored_model_name, str) or not stored_model_name.strip():
                raise ValueError(
                    f"Model metadata at {metadata_path} has an invalid model_name."
                )
            model_name = stored_model_name

    return model, model_name


def predict_transaction_risk(payload: dict[str, object]) -> dict[str, object]:
    """Return a dashboard-ready prediction for one raw transaction payload.

    The saved pipeline owns input alias handling, leak removal, feature
    engineering, encoding, and scaling, matching the training transformations.
    """
    model, model_name = _load_model(_configured_model_path())

    try:
        import pandas as pd
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "ML dependencies are missing; install them with "
            "`python -m pip install -r requirements-ml.txt`."
        ) from exc

    if not isinstance(payload, dict):
        raise TypeError("Transaction risk payload must be a dictionary.")
    frame = pd.DataFrame([payload])
    classes = [str(label) for label in model.classes_]
    if len(classes) != len(EXPECTED_CLASSES) or set(classes) != set(EXPECTED_CLASSES):
        raise ValueError(
            f"Risk model classes must be {EXPECTED_CLASSES}; got {classes}."
        )

    raw_probabilities = model.predict_proba(frame)[0]
    if len(raw_probabilities) != len(classes):
        raise ValueError(
            "Risk model returned a probability vector with an unexpected length."
        )
    probabilities = {
        label: float(probability)
        for label, probability in zip(classes, raw_probabilities)
    }
    if not all(
        math.isfinite(probability) and 0.0 <= probability <= 1.0
        for probability in probabilities.values()
    ):
        raise ValueError("Risk model returned probabilities outside [0.0, 1.0].")
    if not math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-6):
        raise ValueError("Risk model probabilities do not sum to 1.0.")

    predicted_label = str(model.predict(frame)[0])
    if predicted_label not in probabilities:
        raise ValueError(f"Risk model predicted an unknown class: {predicted_label}.")
    fraud_score = min(1.0, max(0.0, 1.0 - probabilities["allow"]))

    return {
        "predicted_label": predicted_label,
        "fraud_score": float(fraud_score),
        "probabilities": probabilities,
        "model_name": model_name,
    }
