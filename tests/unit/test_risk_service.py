"""Unit tests for transaction risk evaluation and event persistence."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.core.enums import AccountStatus, RiskDecision as RiskDisposition, TxStatus, TxType
from backend.core.risk_config import RiskSettings
from backend.models import Account, Base, Review, RiskAssessment, Transaction, User
from backend.services.risk_service import evaluate_transaction_risk


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def create_account(db: Session, owner_id, status=AccountStatus.VERIFIED) -> Account:
    account = Account(
        owner_id=owner_id,
        currency="CAD",
        status=status,
        is_sandbox=True,
        cached_balance_cents=0,
    )
    db.add(account)
    db.flush()
    return account


def create_transaction(
    db: Session,
    *,
    tx_type: TxType,
    amount_cents: int,
    source: Account | None = None,
    destination: Account | None = None,
    status: TxStatus = TxStatus.PENDING,
    created_at: datetime,
) -> Transaction:
    transaction = Transaction(
        tx_type=tx_type,
        status=status,
        currency="CAD",
        amount_cents=amount_cents,
        source_account_id=source.id if source else None,
        destination_account_id=destination.id if destination else None,
        idempotency_key=f"risk-test-{uuid4().hex}",
        created_at=created_at,
    )
    db.add(transaction)
    db.flush()
    return transaction


def create_user(db: Session) -> User:
    user = User(
        email=f"{uuid4().hex}@example.test",
        password_hash="test-password-hash",
    )
    db.add(user)
    db.flush()
    return user


def test_verified_transaction_is_allowed_without_creating_risk_records(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    source = create_account(db, user.id)
    destination = create_account(db, user.id)
    transaction = create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=1_000,
        source=source,
        destination=destination,
        created_at=now,
    )

    decision = evaluate_transaction_risk(db, transaction, now=now)

    assert decision.allowed is True
    assert decision.reason_code == "approved"
    assert db.scalars(select(RiskAssessment)).all() == []
    assert db.scalars(select(Review)).all() == []


def test_status_and_per_transaction_cap_rejections_are_persisted(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    unverified = create_account(db, user.id, AccountStatus.UNVERIFIED)
    destination = create_account(db, user.id)
    transfer = create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=1_000,
        source=unverified,
        destination=destination,
        created_at=now,
    )

    status_decision = evaluate_transaction_risk(db, transfer, now=now)

    assert status_decision.allowed is False
    assert status_decision.reason_code == "account_status_disallowed"

    policy = replace(RiskSettings().verified, max_deposit_cents=500)
    settings = RiskSettings(verified=policy)
    deposit = create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=501,
        destination=destination,
        created_at=now,
    )

    cap_decision = evaluate_transaction_risk(
        db,
        deposit,
        settings=settings,
        now=now,
    )

    assert cap_decision.allowed is False
    assert cap_decision.reason_code == "transaction_cap_exceeded"
    assessments = db.scalars(select(RiskAssessment)).all()
    assert [assessment.decision for assessment in assessments] == [
        RiskDisposition.REJECT,
        RiskDisposition.REJECT,
    ]
    assert set(json.loads(assessments[0].triggered_rules_json)) == {
        "account_status_disallowed",
        "transaction_cap_exceeded",
    }
    assert db.scalars(select(Review)).all() == []


def test_daily_volume_is_rolling_and_includes_only_posted_transactions(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    destination = create_account(db, user.id)
    create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=3_000_000,
        destination=destination,
        status=TxStatus.POSTED,
        created_at=now - timedelta(hours=23),
    )
    create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=4_000_000,
        destination=destination,
        status=TxStatus.POSTED,
        created_at=now - timedelta(hours=24, seconds=1),
    )
    create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=1_000_000,
        destination=destination,
        status=TxStatus.REJECTED,
        created_at=now - timedelta(hours=1),
    )
    current = create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=2_000_000,
        destination=destination,
        created_at=now,
    )
    settings = RiskSettings(high_value_review_threshold_cents=3_000_000)

    decision = evaluate_transaction_risk(
        db,
        current,
        settings=settings,
        now=now,
    )

    assert decision.allowed is True
    assert decision.reason_code == "approved"
    assert db.scalars(select(RiskAssessment)).all() == []


def test_daily_volume_cap_denies_and_persists_the_trigger(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    destination = create_account(db, user.id)
    create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=4_500_000,
        destination=destination,
        status=TxStatus.POSTED,
        created_at=now - timedelta(hours=1),
    )
    current = create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=1_000_000,
        destination=destination,
        created_at=now,
    )

    decision = evaluate_transaction_risk(db, current, now=now)

    assert decision.allowed is False
    assert decision.reason_code == "daily_volume_cap_exceeded"
    assessment = db.scalar(select(RiskAssessment))
    assert assessment is not None
    assert assessment.decision == RiskDisposition.REJECT
    assert "daily_volume_cap_exceeded" in json.loads(
        assessment.triggered_rules_json
    )


def test_velocity_burst_creates_pending_review_records(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    source = create_account(db, user.id)
    destination = create_account(db, user.id)
    create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=100,
        source=source,
        destination=destination,
        status=TxStatus.POSTED,
        created_at=now - timedelta(seconds=30),
    )
    current = create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=100,
        source=source,
        destination=destination,
        created_at=now,
    )
    settings = RiskSettings(velocity_burst_max_tx_count=1)

    decision = evaluate_transaction_risk(
        db,
        current,
        settings=settings,
        now=now,
    )

    assert decision.allowed is False
    assert decision.reason_code == "velocity_burst_exceeded"
    assessment = db.scalar(select(RiskAssessment))
    assert assessment is not None
    assert assessment.decision == RiskDisposition.REVIEW
    review = db.scalar(select(Review))
    assert review is not None
    assert review.transaction_id == current.id
    assert review.status == "pending"
    assert "velocity" in review.decision_notes


def test_high_value_transaction_is_sent_to_review(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    destination = create_account(db, user.id)
    transaction = create_transaction(
        db,
        tx_type=TxType.DEPOSIT,
        amount_cents=10_000,
        destination=destination,
        created_at=now,
    )
    settings = RiskSettings(high_value_review_threshold_cents=10_000)

    decision = evaluate_transaction_risk(
        db,
        transaction,
        settings=settings,
        now=now,
    )

    assert decision.allowed is False
    assert decision.reason_code == "high_value_review"
    assert db.scalar(select(Review)) is not None


def test_velocity_window_limit_creates_pending_review(db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user = create_user(db)
    source = create_account(db, user.id)
    destination = create_account(db, user.id)
    create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=100,
        source=source,
        destination=destination,
        status=TxStatus.REJECTED,
        created_at=now - timedelta(minutes=5),
    )
    current = create_transaction(
        db,
        tx_type=TxType.TRANSFER,
        amount_cents=100,
        source=source,
        destination=destination,
        created_at=now,
    )
    settings = RiskSettings(
        velocity_burst_max_tx_count=3,
        velocity_max_tx_count=1,
    )

    decision = evaluate_transaction_risk(
        db,
        current,
        settings=settings,
        now=now,
    )

    assert decision.allowed is False
    assert decision.reason_code == "velocity_window_exceeded"
    assert decision.flags == ("velocity_window_exceeded",)
    assert db.scalar(select(Review)) is not None
