"""HTTP-level tests for transaction route contracts and error mappings."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import AccountStatus, RiskDecision as RiskDisposition, TxStatus, UserRole
from backend.db import Base
from backend.models import (
    Account,
    IdempotencyRecord,
    LedgerEntry,
    Review,
    RiskAssessment,
    Transaction,
    User,
)
from backend.transactions import get_db_session, router


@pytest.fixture
def transaction_api(
    seed_clearing_account,
) -> Iterator[tuple[TestClient, dict[str, str], Engine]]:
    """Create an isolated API app with a seeded user and clearing account."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        user = User(
            email="api-customer@example.com",
            password_hash="hashed-password",
        )
        db.add(user)
        db.flush()

        deposit_account = Account(
            owner_id=user.id,
            currency="CAD",
            status=AccountStatus.UNVERIFIED,
            is_sandbox=True,
            cached_balance_cents=0,
        )
        source_account = Account(
            owner_id=user.id,
            currency="CAD",
            status=AccountStatus.VERIFIED,
            is_sandbox=True,
            cached_balance_cents=500,
        )
        destination_account = Account(
            owner_id=user.id,
            currency="CAD",
            status=AccountStatus.VERIFIED,
            is_sandbox=True,
            cached_balance_cents=0,
        )
        review_source_account = Account(
            owner_id=user.id,
            currency="CAD",
            status=AccountStatus.VERIFIED,
            is_sandbox=True,
            cached_balance_cents=1_000_000,
        )
        db.add_all(
            [
                deposit_account,
                source_account,
                destination_account,
                review_source_account,
            ]
        )
        db.flush()
        seed_clearing_account(db)
        db.commit()

        authenticated_user = AuthenticatedUser(
            id=user.id,
            email=user.email,
            role=UserRole.CUSTOMER,
        )
        account_ids = {
            "deposit": str(deposit_account.id),
            "source": str(source_account.id),
            "destination": str(destination_account.id),
            "review_source": str(review_source_account.id),
        }

    app = FastAPI()
    app.include_router(router)

    def override_user() -> AuthenticatedUser:
        return authenticated_user

    def override_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_db_session] = override_db

    with TestClient(app) as client:
        yield client, account_ids, engine

    engine.dispose()


def _assert_unposted_risk_outcome(
    engine: Engine,
    account_ids: dict[str, str],
    idempotency_key: str,
    *,
    transaction_status: TxStatus,
    risk_decision: RiskDisposition,
    reason_code: str,
    review_status: str | None,
    balances: dict[str, int],
) -> None:
    with Session(engine) as db:
        transaction = db.scalar(
            select(Transaction).where(
                Transaction.idempotency_key == idempotency_key
            )
        )
        assert transaction is not None
        assert transaction.status == transaction_status

        assessments = db.scalars(
            select(RiskAssessment).where(
                RiskAssessment.transaction_id == transaction.id
            )
        ).all()
        assert len(assessments) == 1
        assert assessments[0].decision == risk_decision
        assert assessments[0].reason_code == reason_code
        assert assessments[0].reason_message

        review = db.scalar(
            select(Review).where(Review.transaction_id == transaction.id)
        )
        if review_status is None:
            assert review is None
        else:
            assert review is not None
            assert review.status == review_status

        idempotency = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.key == idempotency_key
            )
        )
        assert idempotency is not None
        assert idempotency.transaction_id == transaction.id

        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.transaction_id == transaction.id
            )
        ).all()
        assert entries == []

        for account_name, expected_balance in balances.items():
            account = db.get(Account, UUID(account_ids[account_name]))
            assert account is not None
            assert account.cached_balance_cents == expected_balance


def test_deposit_route_returns_posted_transaction(transaction_api):
    client, account_ids, _ = transaction_api

    response = client.post(
        "/transactions/deposit",
        json={
            "destination_account_id": account_ids["deposit"],
            "amount_cents": 250,
            "currency": "CAD",
            "idempotency_key": "api-deposit-key-001",
        },
    )

    assert response.status_code == 201
    assert response.json()["status"] == "posted"
    assert response.json()["source_account_id"] is None
    assert response.json()["destination_account_id"] == account_ids["deposit"]


def test_transfer_route_maps_insufficient_funds_to_422(transaction_api):
    client, account_ids, _ = transaction_api

    response = client.post(
        "/transactions/transfer",
        json={
            "source_account_id": account_ids["source"],
            "destination_account_id": account_ids["destination"],
            "amount_cents": 1000,
            "currency": "CAD",
            "idempotency_key": "api-transfer-key-001",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Insufficient funds for this transfer."


def test_deposit_route_maps_missing_account_to_404(transaction_api):
    client, _, _ = transaction_api

    response = client.post(
        "/transactions/deposit",
        json={
            "destination_account_id": "00000000-0000-0000-0000-000000000000",
            "amount_cents": 250,
            "currency": "CAD",
            "idempotency_key": "api-deposit-key-404",
        },
    )

    assert response.status_code == 404


def test_transfer_route_returns_structured_and_idempotent_risk_rejection(
    transaction_api,
):
    client, account_ids, engine = transaction_api
    payload = {
        "source_account_id": account_ids["deposit"],
        "destination_account_id": account_ids["destination"],
        "amount_cents": 100,
        "currency": "CAD",
        "idempotency_key": "api-transfer-key-403",
    }

    response = client.post(
        "/transactions/transfer",
        json=payload,
    )
    replay = client.post("/transactions/transfer", json=payload)

    assert response.status_code == 403
    assert response.json()["detail"]["reason_code"] == "account_status_disallowed"
    assert response.json()["detail"]["reason_message"]
    assert replay.status_code == response.status_code
    assert replay.json() == response.json()
    _assert_unposted_risk_outcome(
        engine,
        account_ids,
        payload["idempotency_key"],
        transaction_status=TxStatus.REJECTED,
        risk_decision=RiskDisposition.REJECT,
        reason_code="account_status_disallowed",
        review_status=None,
        balances={"deposit": 0, "destination": 0},
    )


def test_transfer_route_maps_risk_cap_rejection_to_422(transaction_api):
    client, account_ids, engine = transaction_api
    payload = {
        "source_account_id": account_ids["review_source"],
        "destination_account_id": account_ids["destination"],
        "amount_cents": 1_000_001,
        "currency": "CAD",
        "idempotency_key": "api-transfer-key-422",
    }

    response = client.post(
        "/transactions/transfer",
        json=payload,
    )
    replay = client.post("/transactions/transfer", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"]["reason_code"] == "transaction_cap_exceeded"
    assert response.json()["detail"]["reason_message"]
    assert replay.status_code == response.status_code
    assert replay.json() == response.json()
    _assert_unposted_risk_outcome(
        engine,
        account_ids,
        payload["idempotency_key"],
        transaction_status=TxStatus.REJECTED,
        risk_decision=RiskDisposition.REJECT,
        reason_code="transaction_cap_exceeded",
        review_status=None,
        balances={"review_source": 1_000_000, "destination": 0},
    )


def test_transfer_route_returns_202_for_pending_review_and_replay(transaction_api):
    client, account_ids, engine = transaction_api
    payload = {
        "source_account_id": account_ids["review_source"],
        "destination_account_id": account_ids["destination"],
        "amount_cents": 500_000,
        "currency": "CAD",
        "idempotency_key": "api-transfer-key-review",
    }

    response = client.post("/transactions/transfer", json=payload)
    replay = client.post("/transactions/transfer", json=payload)

    assert response.status_code == 202
    assert response.json()["status"] == "under_review"
    assert replay.status_code == 202
    assert replay.json() == response.json()
    _assert_unposted_risk_outcome(
        engine,
        account_ids,
        payload["idempotency_key"],
        transaction_status=TxStatus.UNDER_REVIEW,
        risk_decision=RiskDisposition.REVIEW,
        reason_code="high_value_review",
        review_status="pending",
        balances={"review_source": 1_000_000, "destination": 0},
    )


def test_transaction_route_maps_idempotency_conflict_to_409(transaction_api):
    client, account_ids, _ = transaction_api
    payload = {
        "destination_account_id": account_ids["deposit"],
        "amount_cents": 250,
        "currency": "CAD",
        "idempotency_key": "api-deposit-key-002",
    }

    first_response = client.post("/transactions/deposit", json=payload)
    conflict_response = client.post(
        "/transactions/deposit",
        json={**payload, "amount_cents": 500},
    )

    assert first_response.status_code == 201
    assert conflict_response.status_code == 409
