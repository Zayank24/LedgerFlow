"""Test risk investigations and manual settlement with an isolated database."""

import sys
from datetime import datetime, timedelta, timezone
from types import ModuleType
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import AccountStatus, TxStatus, UserRole
from backend.db import Base
from backend.models.accounts import Account, User
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import AuditLog, Review
from backend.operations import router as operations_router
from backend.services.risk_service import _prior_posted_volume
from backend.transactions import get_db_session, router as transactions_router


@pytest.fixture
def operations_api(seed_clearing_account):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        customer = User(email="ops-customer@example.com", password_hash="test")
        admin = User(
            email="ops-admin@example.com", password_hash="test", role=UserRole.ADMIN
        )
        db.add_all([customer, admin])
        db.flush()
        source = Account(
            owner_id=customer.id,
            status=AccountStatus.VERIFIED,
            currency="CAD",
            is_sandbox=True,
            cached_balance_cents=1_000_000,
        )
        destination = Account(
            owner_id=customer.id,
            status=AccountStatus.VERIFIED,
            currency="CAD",
            is_sandbox=True,
            cached_balance_cents=0,
        )
        db.add_all([source, destination])
        db.flush()
        clearing = seed_clearing_account(db)
        ids = {
            "source": str(source.id),
            "destination": str(destination.id),
            "clearing": str(clearing.id),
        }
        users = {
            "customer": AuthenticatedUser(
                id=customer.id, email=customer.email, role=UserRole.CUSTOMER
            ),
            "admin": AuthenticatedUser(
                id=admin.id, email=admin.email, role=UserRole.ADMIN
            ),
        }
        db.commit()

    identity = {"role": "customer"}
    app = FastAPI()
    app.include_router(transactions_router)
    app.include_router(operations_router)

    def current_user():
        return users[identity["role"]]

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_db_session] = session

    with TestClient(app) as client:
        yield client, engine, ids, identity

    engine.dispose()


def _hold_deposit(client, ids):
    payload = {
        "destination_account_id": ids["destination"],
        "amount_cents": 500_000,
        "currency": "CAD",
        "idempotency_key": "operations-deposit-test",
    }
    response = client.post("/transactions/deposit", json=payload)
    assert response.status_code == 202, response.text
    return payload, response.json()["id"]


def _hold_transfer(client, ids):
    payload = {
        "source_account_id": ids["source"],
        "destination_account_id": ids["destination"],
        "amount_cents": 500_000,
        "currency": "CAD",
        "idempotency_key": "operations-transfer-test",
    }
    response = client.post("/transactions/transfer", json=payload)
    assert response.status_code == 202, response.text
    return payload, response.json()["id"]


def _case(client, tx_id):
    result = client.get(f"/admin/operations/cases/{tx_id}")
    assert result.status_code == 200, result.text
    return result.json()


def _decide(client, review_id, action):
    return client.post(
        f"/admin/operations/reviews/{review_id}/{action}",
        json={"notes": "Sandbox investigation completed."},
    )


def test_approve_deposit_posts_once_and_preserves_replay(operations_api):
    client, engine, ids, identity = operations_api
    payload, tx_id = _hold_deposit(client, ids)
    identity["role"] = "admin"

    listing = client.get("/admin/operations/cases?status=pending")
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert listing.json()["counts"]["pending"] == 1

    detail = _case(client, tx_id)
    assert detail["entries"] == []
    review_id = detail["review_id"]

    approved = _decide(client, review_id, "approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["transaction_status"] == "posted"
    assert _decide(client, review_id, "approve").status_code == 409

    detail = _case(client, tx_id)
    assert detail["case_status"] == "approved"
    assert sorted(entry["amount_cents"] for entry in detail["entries"]) == [-500_000, 500_000]
    assert detail["destination"]["balance_cents"] == 500_000
    assert detail["decision_notes"] == "Sandbox investigation completed."

    with Session(engine) as db:
        assert db.get(Account, UUID(ids["clearing"])).cached_balance_cents == -500_000
        audits = db.scalars(select(AuditLog).where(AuditLog.entity_id == tx_id)).all()
        assert len(audits) == 1
        assert audits[0].action == "transaction.review.approved"

    identity["role"] = "customer"
    replay = client.post("/transactions/deposit", json=payload)
    assert replay.status_code == 201
    assert replay.json()["id"] == tx_id
    assert replay.json()["status"] == "posted"


def test_reject_never_posts_and_customer_replay_is_rejected(operations_api):
    client, engine, ids, identity = operations_api
    payload, tx_id = _hold_deposit(client, ids)
    identity["role"] = "admin"
    review_id = _case(client, tx_id)["review_id"]

    rejected = _decide(client, review_id, "reject")
    assert rejected.status_code == 200, rejected.text
    assert _decide(client, review_id, "approve").status_code == 409
    detail = _case(client, tx_id)
    assert detail["case_status"] == "rejected"
    assert detail["entries"] == []
    assert detail["destination"]["balance_cents"] == 0
    assert any(
        item["reason_code"] == "manual_review_rejected"
        for item in detail["assessments"]
    )

    identity["role"] = "customer"
    replay = client.post("/transactions/deposit", json=payload)
    assert replay.status_code == 422
    assert replay.json()["detail"]["reason_code"] == "manual_review_rejected"
    assert "Sandbox investigation" not in replay.text


def test_frozen_account_stays_pending_if_approval_fails(operations_api):
    client, engine, ids, identity = operations_api
    _, tx_id = _hold_deposit(client, ids)
    with Session(engine) as db:
        db.get(Account, UUID(ids["destination"])).status = AccountStatus.FROZEN
        db.commit()

    identity["role"] = "admin"
    review_id = _case(client, tx_id)["review_id"]
    result = _decide(client, review_id, "approve")
    assert result.status_code == 409, result.text
    detail = _case(client, tx_id)
    assert detail["case_status"] == "pending"
    assert detail["entries"] == []
    assert detail["destination"]["balance_cents"] == 0


def test_approve_transfer_creates_balanced_entries(operations_api):
    client, _, ids, identity = operations_api
    _, tx_id = _hold_transfer(client, ids)
    identity["role"] = "admin"
    result = _decide(client, _case(client, tx_id)["review_id"], "approve")
    assert result.status_code == 200, result.text
    detail = _case(client, tx_id)
    assert detail["source"]["balance_cents"] == 500_000
    assert detail["destination"]["balance_cents"] == 500_000
    assert sorted(entry["amount_cents"] for entry in detail["entries"]) == [-500_000, 500_000]


def test_approval_rechecks_transfer_funds(operations_api):
    client, engine, ids, identity = operations_api
    _, tx_id = _hold_transfer(client, ids)
    with Session(engine) as db:
        # simulate a balance change while the transaction was held
        db.get(Account, UUID(ids["source"])).cached_balance_cents = 100
        db.commit()

    identity["role"] = "admin"
    review_id = _case(client, tx_id)["review_id"]
    result = _decide(client, review_id, "approve")
    assert result.status_code == 409
    assert "Insufficient funds" in result.text
    detail = _case(client, tx_id)
    assert detail["entries"] == []
    assert detail["case_status"] == "pending"


def test_only_admin_can_access_operations(operations_api):
    client, engine, ids, identity = operations_api
    _, tx_id = _hold_deposit(client, ids)
    with Session(engine) as db:
        review_id = str(db.scalar(select(Review).where(
            Review.transaction_id == UUID(tx_id)
        )).id)
    assert client.get("/admin/operations/cases").status_code == 403
    assert client.get(f"/admin/operations/cases/{tx_id}").status_code == 403
    assert _decide(client, review_id, "approve").status_code == 403


def test_hard_rejection_appears_without_review_actions(operations_api):
    client, _, ids, identity = operations_api
    rejected = client.post("/transactions/deposit", json={
        "destination_account_id": ids["destination"],
        "amount_cents": 2_000_001,
        "currency": "CAD",
        "idempotency_key": "operations-auto-reject",
    })
    assert rejected.status_code == 422
    identity["role"] = "admin"
    response = client.get("/admin/operations/cases?status=auto_rejected&q=cap")
    assert response.status_code == 200, response.text
    cases = response.json()
    assert cases["total"] == 1
    assert cases["counts"]["auto_rejected"] == 1
    assert cases["items"][0]["review_id"] is None


def test_released_old_hold_counts_toward_current_volume(operations_api):
    client, engine, ids, identity = operations_api
    _, tx_id = _hold_deposit(client, ids)
    with Session(engine) as db:
        db.get(Transaction, UUID(tx_id)).created_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()

    identity["role"] = "admin"
    result = _decide(client, _case(client, tx_id)["review_id"], "approve")
    assert result.status_code == 200, result.text
    with Session(engine) as db:
        now = datetime.now(timezone.utc)
        from uuid import uuid4
        assert _prior_posted_volume(
            db, UUID(ids["destination"]), uuid4(), now - timedelta(hours=24), now
        ) == 500_000


def test_prediction_adapter_reads_actual_inference_shape(operations_api, monkeypatch):
    client, _, ids, identity = operations_api
    _, tx_id = _hold_deposit(client, ids)

    # stub only the model helper, not the feature creation or investigation endpoint
    model = ModuleType("backend.services.ml_service")

    def predict(features):
        assert features["amount_cents"] == 500_000
        assert features["account_status"] == "verified"
        assert "velocity_burst_count" in features
        return {
            "model_name": "test-model",
            "predicted_label": "pending_review",
            "fraud_score": 0.8,
            "probabilities": {"allow": 0.2, "pending_review": 0.6, "reject": 0.2},
        }

    model.predict_transaction_risk = predict
    monkeypatch.setitem(sys.modules, "backend.services.ml_service", model)
    identity["role"] = "admin"
    prediction = _case(client, tx_id)["predictions"][0]
    assert prediction["available"]
    assert prediction["predicted_label"] == "pending_review"
    assert prediction["probabilities"]["allow"] == 0.2
