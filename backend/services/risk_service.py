"""Evaluate transaction risk rules and persist review or denial outcomes."""

from datetime import datetime, timedelta, timezone
import json
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.core.enums import RiskDecision as RiskDisposition
from backend.core.enums import TxStatus, TxType
from backend.core.risk_config import RiskDecision, RiskSettings, risk_settings
from backend.models.accounts import Account
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import Review, RiskAssessment


_OPERATION_POLICY_FIELDS = {
    TxType.DEPOSIT: ("allow_deposit", "max_deposit_cents"),
    TxType.TRANSFER: ("allow_transfer", "max_transfer_cents"),
    TxType.WITHDRAWAL: ("allow_withdraw", "max_withdraw_cents"),
}

_PENDING_REVIEW_CODES = frozenset(
    {
        "velocity_burst_exceeded",
        "velocity_window_exceeded",
        "high_value_review",
    }
)


def decision_requires_review(decision: RiskDecision) -> bool:
    """Return whether a non-allow decision should wait for manual review."""
    return decision.reason_code in _PENDING_REVIEW_CODES


def _transaction_account_ids(transaction: Transaction) -> tuple[UUID, ...]:
    """Return each account whose policy and activity applies to this operation."""
    if transaction.tx_type == TxType.DEPOSIT:
        return (transaction.destination_account_id,) if transaction.destination_account_id else ()
    if transaction.tx_type == TxType.WITHDRAWAL:
        return (transaction.source_account_id,) if transaction.source_account_id else ()
    if transaction.tx_type == TxType.TRANSFER:
        return tuple(
            dict.fromkeys(
                account_id
                for account_id in (
                    transaction.source_account_id,
                    transaction.destination_account_id,
                )
                if account_id is not None
            )
        )
    return ()


def _account_activity_filter(
    account_id: UUID,
    transaction_id: UUID,
    start: datetime,
    end: datetime,
):
    """Filter prior transaction attempts involving one account in a time window."""
    return (
        Transaction.id != transaction_id,
        Transaction.created_at >= start,
        Transaction.created_at <= end,
        or_(
            Transaction.source_account_id == account_id,
            Transaction.destination_account_id == account_id,
        ),
    )


def _prior_transaction_count(
    db: Session,
    account_id: UUID,
    transaction_id: UUID,
    start: datetime,
    end: datetime,
) -> int:
    """Count prior attempts, including rejected attempts, to resist retry bursts."""
    count = db.scalar(
        select(func.count(Transaction.id)).where(
            *_account_activity_filter(account_id, transaction_id, start, end)
        )
    )
    return int(count or 0)


def _prior_posted_volume(
    db: Session,
    account_id: UUID,
    transaction_id: UUID,
    start: datetime,
    end: datetime,
) -> int:
    """Sum only completed transaction volume for an account in the rolling window."""
    # use the ledger posting time for held transactions released later
    posted_at = (
        select(func.max(LedgerEntry.created_at))
        .where(LedgerEntry.transaction_id == Transaction.id)
        .correlate(Transaction)
        .scalar_subquery()
    )
    effective_time = func.coalesce(posted_at, Transaction.created_at)
    volume = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_cents), 0)).where(
            Transaction.id != transaction_id,
            effective_time >= start,
            effective_time <= end,
            or_(
                Transaction.source_account_id == account_id,
                Transaction.destination_account_id == account_id,
            ),
            Transaction.status == TxStatus.POSTED,
        )
    )
    return int(volume or 0)


def _persist_risk_outcome(
    db: Session,
    transaction: Transaction,
    decision: RiskDecision,
    disposition: RiskDisposition,
) -> None:
    """Add a risk assessment and, when needed, a pending manual review."""
    db.add(
        RiskAssessment(
            transaction_id=transaction.id,
            model_version="rules-only-v1",
            risk_score=1.0 if disposition == RiskDisposition.REJECT else 0.5,
            decision=disposition,
            reason_code=decision.reason_code,
            reason_message=decision.reason_message,
            triggered_rules_json=json.dumps(list(decision.flags), separators=(",", ":")),
        )
    )

    if disposition == RiskDisposition.REVIEW:
        existing_review_id = db.scalar(
            select(Review.id).where(Review.transaction_id == transaction.id)
        )
        if existing_review_id is None:
            db.add(
                Review(
                    transaction_id=transaction.id,
                    status="pending",
                    decision_notes=decision.reason_message,
                )
            )

    # The caller owns the surrounding transaction and decides when to commit.
    db.flush()


def evaluate_transaction_risk(
    db: Session,
    transaction: Transaction,
    *,
    settings: RiskSettings = risk_settings,
    now: datetime | None = None,
    persist_outcome: bool = True,
) -> RiskDecision:
    """Evaluate a persisted transaction and record denied or review outcomes.

    Transfers are checked against both accounts. Daily volume counts posted
    transactions in the preceding 24 hours; velocity counts all prior attempts
    so rejected transactions cannot be retried rapidly without consequence.
    This function flushes risk records but leaves commit/rollback ownership to
    the caller.
    """
    if transaction.id is None:
        raise ValueError("Risk evaluation requires a persisted transaction.")
    persisted_transaction = db.get(Transaction, transaction.id)
    if persisted_transaction is None:
        raise ValueError("Risk evaluation requires a persisted transaction.")

    evaluated_at = now or datetime.now(timezone.utc)
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("Risk evaluation time must be timezone-aware.")

    operation_fields = _OPERATION_POLICY_FIELDS.get(persisted_transaction.tx_type)
    hard_flags: list[str] = []
    hard_messages: list[str] = []
    review_flags: list[str] = []
    review_messages: list[str] = []

    if operation_fields is None:
        hard_flags.append("unsupported_transaction_type")
        hard_messages.append("This transaction type is not supported by risk policy.")
        account_ids: tuple[UUID, ...] = ()
    else:
        account_ids = _transaction_account_ids(persisted_transaction)
        if not account_ids:
            hard_flags.append("account_missing")
            hard_messages.append("The transaction does not identify an account to evaluate.")

    accounts = db.scalars(
        select(Account).where(Account.id.in_(account_ids))
    ).all() if account_ids else []
    accounts_by_id = {account.id: account for account in accounts}

    for account_id in account_ids:
        account = accounts_by_id.get(account_id)
        if account is None:
            hard_flags.append("account_missing")
            hard_messages.append(f"Account {account_id} no longer exists.")
            continue

        try:
            policy = settings.policy_for(account.status)
        except ValueError:
            hard_flags.append("unsupported_account_status")
            hard_messages.append(
                f"Account {account_id} has a status not supported by risk policy."
            )
            continue

        allow_field, cap_field = operation_fields
        if not getattr(policy, allow_field):
            hard_flags.append("account_status_disallowed")
            hard_messages.append(
                f"Account {account_id} status does not allow this transaction."
            )

        transaction_cap = getattr(policy, cap_field)
        if (
            transaction_cap is not None
            and persisted_transaction.amount_cents > transaction_cap
        ):
            hard_flags.append("transaction_cap_exceeded")
            hard_messages.append(
                f"Transaction amount exceeds the per-transaction cap for account {account_id}."
            )

        if policy.daily_volume_cap_cents is not None:
            volume_start = evaluated_at - timedelta(hours=24)
            prior_volume = _prior_posted_volume(
                db,
                account_id,
                persisted_transaction.id,
                volume_start,
                evaluated_at,
            )
            if prior_volume + persisted_transaction.amount_cents > policy.daily_volume_cap_cents:
                hard_flags.append("daily_volume_cap_exceeded")
                hard_messages.append(
                    f"Transaction would exceed the rolling 24-hour volume cap for account {account_id}."
                )

        burst_start = evaluated_at - timedelta(
            seconds=settings.velocity_burst_window_seconds
        )
        burst_count = _prior_transaction_count(
            db,
            account_id,
            persisted_transaction.id,
            burst_start,
            evaluated_at,
        )
        if burst_count + 1 > settings.velocity_burst_max_tx_count:
            review_flags.append("velocity_burst_exceeded")
            review_messages.append(
                "Transaction count exceeds the configured short-window velocity limit."
            )

        velocity_start = evaluated_at - timedelta(
            seconds=settings.velocity_window_seconds
        )
        velocity_count = _prior_transaction_count(
            db,
            account_id,
            persisted_transaction.id,
            velocity_start,
            evaluated_at,
        )
        if velocity_count + 1 > settings.velocity_max_tx_count:
            review_flags.append("velocity_window_exceeded")
            review_messages.append(
                "Transaction count exceeds the configured velocity-window limit."
            )

    if (
        persisted_transaction.amount_cents
        >= settings.high_value_review_threshold_cents
    ):
        review_flags.append("high_value_review")
        review_messages.append(
            "Transaction amount meets the configured high-value review threshold."
        )

    if hard_flags:
        flags = tuple(dict.fromkeys(hard_flags + review_flags))
        decision = RiskDecision(
            allowed=False,
            reason_code=hard_flags[0],
            reason_message=" ".join(dict.fromkeys(hard_messages + review_messages)),
            flags=flags,
        )
        if persist_outcome:
            _persist_risk_outcome(
                db,
                persisted_transaction,
                decision,
                RiskDisposition.REJECT,
            )
        return decision

    if review_flags:
        flags = tuple(dict.fromkeys(review_flags))
        decision = RiskDecision(
            allowed=False,
            reason_code=review_flags[0],
            reason_message=" ".join(dict.fromkeys(review_messages)),
            flags=flags,
        )
        if persist_outcome:
            _persist_risk_outcome(
                db,
                persisted_transaction,
                decision,
                RiskDisposition.REVIEW,
            )
        return decision

    return RiskDecision(
        allowed=True,
        reason_code="approved",
        reason_message="Transaction passed configured risk checks.",
    )
