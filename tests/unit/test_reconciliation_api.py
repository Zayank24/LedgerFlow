from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.routes import reconciliation as reconciliation_routes
from backend.routes.reconciliation import router


@pytest.fixture
def api() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(router)
    with reconciliation_routes._STORE_LOCK:
        reconciliation_routes._RUNS.clear()
        reconciliation_routes._MISMATCHES.clear()
        reconciliation_routes._COMPENSATING_ENTRIES.clear()
    with TestClient(app) as client:
        yield client
    with reconciliation_routes._STORE_LOCK:
        reconciliation_routes._RUNS.clear()
        reconciliation_routes._MISMATCHES.clear()
        reconciliation_routes._COMPENSATING_ENTRIES.clear()


def _records(*, amount=1000, currency="CAD", status="posted"):
    return {
        "internal_txs": [
            {
                "transaction_id": "txn-1",
                "amount_cents": 1000,
                "currency": "CAD",
                "status": "posted",
            }
        ],
        "external_records": [
            {
                "external_ref_id": "ext-1",
                "transaction_id": "txn-1",
                "amount_cents": amount,
                "currency": currency,
                "status": status,
                "settled_at": "2025-01-15T10:00:00Z",
            }
        ],
    }


def test_run_reconciliation_and_list_summaries_and_mismatches(api):
    response = api.post("/reconciliation/run", json=_records(amount=900))

    assert response.status_code == 200
    result = response.json()
    assert result["matched_count"] == 0
    assert result["mismatch_count"] == 1
    assert result["mismatches"][0]["mismatch_type"] == "amount_mismatch"
    mismatch_id = result["mismatches"][0]["mismatch_id"]

    assert api.get("/reconciliation/runs").json()[0]["run_id"] == result["run_id"]
    listed = api.get(
        "/reconciliation/mismatches",
        params={"status": "open", "mismatch_type": "amount_mismatch"},
    ).json()
    assert listed[0]["mismatch_id"] == mismatch_id
    assert api.get(
        "/reconciliation/mismatches",
        params={"mismatch_type": "status_mismatch"},
    ).json() == []


def test_sandbox_catalog_and_scenario_execution(api):
    catalog = api.get("/sandbox/scenarios")
    assert catalog.status_code == 200
    assert {item["name"] for item in catalog.json()} >= {"amount_tamper"}

    result = api.post(
        "/sandbox/scenarios/amount_tamper",
        json={
            "internal_txs": [
                {
                    "transaction_id": "txn-1",
                    "amount_cents": 1000,
                    "currency": "CAD",
                    "status": "posted",
                }
            ],
            "external_records": [
                {
                    "external_ref_id": "ext-1",
                    "transaction_id": "txn-1",
                    "amount_cents": 1000,
                    "currency": "CAD",
                    "status": "posted",
                    "settled_at": "2025-01-15T10:00:00Z",
                }
            ],
        },
    )

    assert result.status_code == 200
    assert result.json()["scenario"]["expected_mismatch_type"] == "amount_mismatch"
    assert result.json()["reconciliation"]["mismatches"][0]["mismatch_type"] == "amount_mismatch"
    assert result.json()["audit_event"]["action"] == "sandbox.scenario_executed"


def test_sandbox_scenario_uses_clean_default_feed_baseline(api):
    result = api.post("/sandbox/scenarios/amount_tamper")

    assert result.status_code == 200
    mismatches = result.json()["reconciliation"]["mismatches"]
    assert len(mismatches) == 1
    assert mismatches[0]["mismatch_type"] == "amount_mismatch"


def test_reconciliation_without_payload_loads_default_feed(api, monkeypatch):
    monkeypatch.setattr(
        reconciliation_routes,
        "_default_internal_transactions",
        lambda: [
            {
                "transaction_id": "txn-001",
                "amount_cents": 12500,
                "currency": "CAD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-002",
                "amount_cents": 4999,
                "currency": "CAD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-003",
                "amount_cents": 2500,
                "currency": "CAD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-004",
                "amount_cents": 7500,
                "currency": "USD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-005",
                "amount_cents": 2000,
                "currency": "CAD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-006",
                "amount_cents": 8100,
                "currency": "CAD",
                "status": "posted",
            },
            {
                "transaction_id": "txn-007",
                "amount_cents": 1000,
                "currency": "EUR",
                "status": "posted",
            },
        ],
    )

    result = api.post("/reconciliation/run")

    assert result.status_code == 200
    assert result.json()["mismatch_count"] == 5
    assert result.json()["net_diff_cents"] == 12299


def test_unknown_scenario_returns_not_found(api):
    response = api.post("/sandbox/scenarios/not-a-scenario", json=_records())

    assert response.status_code == 404


def test_compensation_happy_path_and_resolved_conflict(api):
    run = api.post("/reconciliation/run", json=_records(amount=900)).json()
    mismatch_id = run["mismatches"][0]["mismatch_id"]

    response = api.post(
        f"/reconciliation/mismatches/{mismatch_id}/compensate",
        json={"actor": "operator-1", "reason": "Confirmed settlement"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["compensating_entry"]["amount_cents"] == -100
    assert body["mismatch"]["status"] == "resolved"
    assert body["audit_event"]["action"] == "reconciliation.compensating_entry_created"
    assert api.post(
        f"/reconciliation/mismatches/{mismatch_id}/compensate",
        json={"actor": "operator-1", "reason": "Retry"},
    ).status_code == 409


def test_compensation_rejects_unsupported_mismatch(api):
    run = api.post(
        "/reconciliation/run",
        json=_records(currency="USD"),
    ).json()
    mismatch_id = run["mismatches"][0]["mismatch_id"]

    response = api.post(
        f"/reconciliation/mismatches/{mismatch_id}/compensate",
        json={"actor": "operator-1", "reason": "Review"},
    )

    assert response.status_code == 400
    assert "Currency mismatches require manual review" in response.json()["detail"]


def test_compensation_unknown_mismatch_returns_not_found(api):
    response = api.post(
        "/reconciliation/mismatches/unknown/compensate",
        json={"actor": "operator-1", "reason": "Review"},
    )

    assert response.status_code == 404
