import json

import pandas as pd
import pytest

from backend.services import ml_service
from ml.eda import deduplicate_for_modeling
from ml.train import train_and_export
from scripts.generate_synthetic_data import FIELDS, generate_rows


@pytest.fixture(scope="module")
def trained_artifact(tmp_path_factory):
    artifact_dir = tmp_path_factory.mktemp("risk-model")
    dataset_path = artifact_dir / "synthetic_transactions_deduplicated.csv"
    model_path = artifact_dir / "risk_model.joblib"
    metadata_path = artifact_dir / "model_metadata.json"
    generated_rows = pd.DataFrame(generate_rows(1000), columns=FIELDS)
    deduplicate_for_modeling(generated_rows).to_csv(dataset_path, index=False)
    metadata = train_and_export(dataset_path, model_path, metadata_path)
    return artifact_dir, generated_rows, metadata


@pytest.fixture
def configured_model(trained_artifact, monkeypatch):
    artifact_dir, generated_rows, metadata = trained_artifact
    monkeypatch.setenv(
        ml_service.MODEL_PATH_ENV,
        str(artifact_dir / "risk_model.joblib"),
    )
    ml_service._load_model.cache_clear()
    yield generated_rows, metadata
    ml_service._load_model.cache_clear()


def test_predict_returns_json_ready_probabilities_and_cached_model(
    configured_model,
):
    generated_rows, metadata = configured_model
    payload = generated_rows.loc[
        generated_rows["scenario_tag"] == "normal-verified-deposit"
    ].iloc[0].to_dict()

    result = ml_service.predict_transaction_risk(payload)
    cached_model = ml_service._load_model(ml_service._configured_model_path())

    assert set(result) == {
        "predicted_label",
        "fraud_score",
        "probabilities",
        "model_name",
    }
    assert result["model_name"] == metadata["model_name"]
    assert set(result["probabilities"]) == {"allow", "pending_review", "reject"}
    assert sum(result["probabilities"].values()) == pytest.approx(1.0)
    assert 0.0 <= result["fraud_score"] <= 1.0
    assert result["fraud_score"] == pytest.approx(
        1.0 - result["probabilities"]["allow"]
    )
    assert cached_model is ml_service._load_model(ml_service._configured_model_path())
    json.dumps(result)


def test_known_normal_row_has_lower_score_than_cap_and_burst_rows(configured_model):
    generated_rows, _ = configured_model
    normal_payload = generated_rows.loc[
        generated_rows["scenario_tag"] == "normal-verified-deposit"
    ].iloc[0].to_dict()
    cap_payload = generated_rows.loc[
        generated_rows["scenario_tag"] == "verified-transfer-cap-breach"
    ].iloc[0].to_dict()
    burst_payload = generated_rows.loc[
        generated_rows["scenario_tag"] == "velocity-burst-review"
    ].iloc[0].to_dict()

    normal_score = ml_service.predict_transaction_risk(normal_payload)["fraud_score"]
    cap_score = ml_service.predict_transaction_risk(cap_payload)["fraud_score"]
    burst_score = ml_service.predict_transaction_risk(burst_payload)["fraud_score"]

    assert normal_score < 0.5
    assert cap_score > 0.5
    assert burst_score > 0.5


def test_missing_model_error_explains_how_to_generate_artifact(
    tmp_path,
    monkeypatch,
):
    missing_model = tmp_path / "not-generated.joblib"
    monkeypatch.setenv(ml_service.MODEL_PATH_ENV, str(missing_model))
    ml_service._load_model.cache_clear()

    with pytest.raises(FileNotFoundError) as error:
        ml_service.predict_transaction_risk({})

    message = str(error.value)
    assert str(missing_model) in message
    assert "python -m ml.train" in message
