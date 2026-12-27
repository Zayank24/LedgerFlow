"""Unit tests for atomic transaction posting, idempotency, and rollback behavior."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from backend.core.enums import AccountStatus, EntrySide, RiskDecision, TxStatus
from backend.models import (
    Account,
    Base,
    IdempotencyRecord,
    LedgerEntry,
    Review,
    RiskAssessment,
    Transaction,
    User,
)
from backend.schemas.transactions import DepositRequest, TransferRequest
from backend.services.transaction_service import (
    IdempotencyConflictError,
    AccountNotFoundError,
    InsufficientFundsError,
    RiskRejectedError,
    create_deposit,
    create_transfer,
)


@pytest.fixture
def db():
    """Create an isolated in-memory database for each service test."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def create_user(db: Session) -> User:
    """Insert a customer row required by account ownership checks."""
    user = User(email="customer@example.com", password_hash="hashed-password")
    db.add(user)
    db.flush()
    return user


def create_account(
    db: Session,
    *,
    owner_id,
    status=AccountStatus.VERIFIED,
    is_system_clearing=False,
    balance_cents=0,
) -> Account:
    """Insert a sandbox or system-clearing account with a known balance."""
    account = Account(
        owner_id=owner_id,
        currency="CAD",
        status=status,
        is_system_clearing=is_system_clearing,
        is_sandbox=True,
        cached_balance_cents=balance_cents,
    )
    db.add(account)
    db.flush()
    return account


def test_deposit_posts_balanced_entries_and_replays_without_duplicates(
    db,
    seed_clearing_account,
):
    user = create_user(db)
    destination = create_account(
        db,
        owner_id=user.id,
        status=AccountStatus.UNVERIFIED,
    )
    clearing = seed_clearing_account(db)
    db.commit()

    payload = DepositRequest(
        destination_account_id=destination.id,
        amount_cents=2500,
        currency="CAD",
        idempotency_key="deposit-key-0001",
    )

    result = create_deposit(db, user.id, payload)
    replay = create_deposit(db, user.id, payload)

    assert result.id == replay.id
    assert result.status == TxStatus.POSTED
    assert result.source_account_id is None
    assert result.destination_account_id == destination.id
    assert db.scalar(select(func.count(Transaction.id))) == 1
    assert db.scalar(select(func.count(IdempotencyRecord.id))) == 1
    assert db.get(Account, destination.id).cached_balance_cents == 2500
    assert db.get(Account, clearing.id).cached_balance_cents == -2500

    entries = db.scalars(select(LedgerEntry)).all()
    assert sum(entry.amount_cents for entry in entries) == 0
    assert {entry.side for entry in entries} == {
        EntrySide.DEBIT,
        EntrySide.CREDIT,
    }


def test_same_idempotency_key_with_different_request_conflicts(
    db,
    seed_clearing_account,
):
    user = create_user(db)
    destination = create_account(db, owner_id=user.id)
    seed_clearing_account(db)
    db.commit()

    create_deposit(
        db,
        user.id,
        DepositRequest(
            destination_account_id=destination.id,
            amount_cents=100,
            idempotency_key="deposit-key-0002",
        ),
    )

    with pytest.raises(IdempotencyConflictError):
        create_deposit(
            db,
            user.id,
            DepositRequest(
                destination_account_id=destination.id,
                amount_cents=200,
                idempotency_key="deposit-key-0002",
            ),
        )

    assert db.scalar(select(func.count(Transaction.id))) == 1


def test_deposit_rejects_frozen_account_and_replays_the_persisted_decision(
    db,
    seed_clearing_account,
):
    user = create_user(db)
    destination = create_account(
        db,
        owner_id=user.id,
        status=AccountStatus.FROZEN,
    )
    clearing = seed_clearing_account(db)
    db.commit()

    payload = DepositRequest(
        destination_account_id=destination.id,
        amount_cents=100,
        idempotency_key="deposit-key-frozen",
    )
    with pytest.raises(RiskRejectedError) as initial_error:
        create_deposit(
            db,
            user.id,
            payload,
        )

    with pytest.raises(RiskRejectedError) as replay_error:
        create_deposit(db, user.id, payload)

    assert initial_error.value.reason_code == "account_status_disallowed"
    assert replay_error.value.reason_code == initial_error.value.reason_code
    assert replay_error.value.reason_message == initial_error.value.reason_message
    assert db.scalar(select(func.count(Transaction.id))) == 1
    rejected = db.scalar(select(Transaction))
    assert rejected.status == TxStatus.REJECTED
    assert db.scalar(select(func.count(IdempotencyRecord.id))) == 1
    assert db.scalar(select(func.count(RiskAssessment.id))) == 1
    assessment = db.scalar(select(RiskAssessment))
    assert assessment.reason_code == "account_status_disallowed"
    assert assessment.reason_message == initial_error.value.reason_message
    assert db.scalar(select(func.count(LedgerEntry.id))) == 0
    assert db.get(Account, destination.id).cached_balance_cents == 0
    assert db.get(Account, clearing.id).cached_balance_cents == 0


def test_pending_deposit_is_persisted_and_idempotently_replayed(
    db,
    seed_clearing_account,
):
    user = create_user(db)
    destination = create_account(db, owner_id=user.id)
    clearing = seed_clearing_account(db)
    db.commit()
    payload = DepositRequest(
        destination_account_id=destination.id,
        amount_cents=500_000,
        idempotency_key="deposit-key-review",
    )

    result = create_deposit(db, user.id, payload)
    replay = create_deposit(db, user.id, payload)

    assert result.id == replay.id
    assert result.status == replay.status == TxStatus.UNDER_REVIEW
    assert db.scalar(select(func.count(Transaction.id))) == 1
    assert db.scalar(select(func.count(IdempotencyRecord.id))) == 1
    assert db.scalar(select(func.count(RiskAssessment.id))) == 1
    assert db.scalar(select(func.count(Review.id))) == 1
    assert db.scalar(select(func.count(LedgerEntry.id))) == 0
    assert db.get(Account, destination.id).cached_balance_cents == 0
    assert db.get(Account, clearing.id).cached_balance_cents == 0


def test_pending_transfer_does_not_debit_either_account(db):
    user = create_user(db)
    source = create_account(db, owner_id=user.id, balance_cents=1_000_000)
    destination = create_account(db, owner_id=user.id)
    db.commit()

    result = create_transfer(
        db,
        user.id,
        TransferRequest(
            source_account_id=source.id,
            destination_account_id=destination.id,
            amount_cents=500_000,
            idempotency_key="transfer-key-review",
        ),
    )

    assert result.status == TxStatus.UNDER_REVIEW
    assert db.scalar(select(func.count(RiskAssessment.id))) == 1
    assessment = db.scalar(select(RiskAssessment))
    assert assessment.decision == RiskDecision.REVIEW
    assert db.scalar(select(func.count(Review.id))) == 1
    assert db.scalar(select(func.count(LedgerEntry.id))) == 0
    assert db.get(Account, source.id).cached_balance_cents == 1_000_000
    assert db.get(Account, destination.id).cached_balance_cents == 0


def test_rejected_transfer_persists_decision_without_ledger_mutations(db):
    user = create_user(db)
    source = create_account(
        db,
        owner_id=user.id,
        status=AccountStatus.FROZEN,
        balance_cents=1_000,
    )
    destination = create_account(db, owner_id=user.id)
    db.commit()

    with pytest.raises(RiskRejectedError) as exc_info:
        create_transfer(
            db,
            user.id,
            TransferRequest(
                source_account_id=source.id,
                destination_account_id=destination.id,
                amount_cents=250,
                idempotency_key="transfer-key-frozen",
            ),
        )

    assert exc_info.value.reason_code == "account_status_disallowed"
    rejected = db.scalar(select(Transaction))
    assert rejected.status == TxStatus.REJECTED
    assert db.scalar(select(func.count(IdempotencyRecord.id))) == 1
    assert db.scalar(select(func.count(RiskAssessment.id))) == 1
    assert db.scalar(select(func.count(Review.id))) == 0
    assert db.scalar(select(func.count(LedgerEntry.id))) == 0
    assert db.get(Account, source.id).cached_balance_cents == 1_000
    assert db.get(Account, destination.id).cached_balance_cents == 0


def test_deposit_reports_missing_destination_account(db):
    user = create_user(db)
    db.commit()

    with pytest.raises(AccountNotFoundError):
        create_deposit(
            db,
            user.id,
            DepositRequest(
                destination_account_id=uuid4(),
                amount_cents=100,
                idempotency_key="deposit-key-missing",
            ),
        )

    assert db.scalar(select(func.count(Transaction.id))) == 0


def test_transfer_updates_balances_and_saves_both_ledger_legs(db):
    user = create_user(db)
    source = create_account(db, owner_id=user.id, balance_cents=5000)
    destination = create_account(db, owner_id=user.id)
    db.commit()

    result = create_transfer(
        db,
        user.id,
        TransferRequest(
            source_account_id=source.id,
            destination_account_id=destination.id,
            amount_cents=1750,
            idempotency_key="transfer-key-0001",
        ),
    )

    assert result.status == TxStatus.POSTED
    assert result.source_account_id == source.id
    assert result.destination_account_id == destination.id
    assert db.get(Account, source.id).cached_balance_cents == 3250
    assert db.get(Account, destination.id).cached_balance_cents == 1750
    assert sum(
        entry.amount_cents for entry in db.scalars(select(LedgerEntry)).all()
    ) == 0


def test_transfer_with_insufficient_funds_rolls_back(db):
    user = create_user(db)
    source = create_account(db, owner_id=user.id, balance_cents=500)
    destination = create_account(db, owner_id=user.id)
    db.commit()

    with pytest.raises(InsufficientFundsError):
        create_transfer(
            db,
            user.id,
            TransferRequest(
                source_account_id=source.id,
                destination_account_id=destination.id,
                amount_cents=1000,
                idempotency_key="transfer-key-0002",
            ),
        )

    assert db.scalar(select(func.count(Transaction.id))) == 0
    assert db.scalar(select(func.count(IdempotencyRecord.id))) == 0
    assert db.get(Account, source.id).cached_balance_cents == 500
    assert db.get(Account, destination.id).cached_balance_cents == 0
