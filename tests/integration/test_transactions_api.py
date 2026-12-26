"""HTTP-level tests for transaction route contracts and error mappings."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import AccountStatus, UserRole
from backend.db import Base
from backend.models import Account, User
from backend.transactions import get_db_session, router


@pytest.fixture
def transaction_api(seed_clearing_account):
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
        db.add_all([deposit_account, source_account, destination_account])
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
        yield client, account_ids

    engine.dispose()


def test_deposit_route_returns_posted_transaction(transaction_api):
    client, account_ids = transaction_api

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
    client, account_ids = transaction_api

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
    client, _ = transaction_api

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


def test_transfer_route_maps_restricted_source_to_403(transaction_api):
    client, account_ids = transaction_api

    response = client.post(
        "/transactions/transfer",
        json={
            "source_account_id": account_ids["deposit"],
            "destination_account_id": account_ids["destination"],
            "amount_cents": 100,
            "currency": "CAD",
            "idempotency_key": "api-transfer-key-403",
        },
    )

    assert response.status_code == 403


def test_transaction_route_maps_idempotency_conflict_to_409(transaction_api):
    client, account_ids = transaction_api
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
