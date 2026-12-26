"""Unit tests for transaction ORM constraints and request/response schemas."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import Base, User
from backend.schemas.transactions import DepositRequest, TransactionRead, TransferRequest
from backend.core.enums import TxStatus, TxType
from uuid import uuid4


def test_user_requires_password_hash():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        session.add(User(email="user@example.com"))
        with pytest.raises(IntegrityError):
            session.commit()


def test_deposit_request_does_not_require_source_account():
    destination_id = uuid4()
    request = DepositRequest(
        destination_account_id=destination_id,
        amount_cents=2550,
        currency="CAD",
        idempotency_key="deposit-test-key",
    )

    assert request.destination_account_id == destination_id
    assert request.amount_cents == 2550


def test_transfer_request_keeps_source_and_destination_accounts():
    source_id = uuid4()
    destination_id = uuid4()
    request = TransferRequest(
        source_account_id=source_id,
        destination_account_id=destination_id,
        amount_cents=2550,
        currency="CAD",
        idempotency_key="transfer-test-key",
    )

    assert request.source_account_id == source_id
    assert request.destination_account_id == destination_id


def test_transaction_read_returns_account_ids_and_posted_status():
    transaction_id = uuid4()
    destination_id = uuid4()
    response = TransactionRead(
        id=transaction_id,
        tx_type=TxType.DEPOSIT,
        status=TxStatus.POSTED,
        source_account_id=None,
        destination_account_id=destination_id,
        currency="CAD",
        amount_cents=2550,
        idempotency_key="deposit-test-key",
    )

    assert response.id == transaction_id
    assert response.status == TxStatus.POSTED
    assert response.source_account_id is None
    assert response.destination_account_id == destination_id
