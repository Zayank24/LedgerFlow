"""Resolve held sandbox transactions without creating a second transaction."""

import json
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import RiskDecision, TxStatus, TxType
from backend.core.integrity import build_transfer_entries, validate_zero_sum_entries
from backend.models.accounts import Account
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import AuditLog, Review, RiskAssessment
from backend.services.risk_service import (
    decision_requires_review,
    evaluate_transaction_risk,
)


class ReviewError(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def _lock_customer_accounts(
    db: Session, tx: Transaction, reviewer_id: UUID
) -> tuple[Account | None, Account]:
    if tx.tx_type == TxType.DEPOSIT:
        if tx.source_account_id is not None or tx.destination_account_id is None:
            raise ReviewError("Invalid held deposit.")
        ids = [tx.destination_account_id]
    elif tx.tx_type == TxType.TRANSFER:
        if (
            tx.source_account_id is None
            or tx.destination_account_id is None
            or tx.source_account_id == tx.destination_account_id
        ):
            raise ReviewError("Invalid held transfer.")
        ids = sorted([tx.source_account_id, tx.destination_account_id])
    else:
        raise ReviewError("This transaction type cannot be resolved here.")

    # same account lock order as the normal transaction service
    accounts = db.scalars(
        select(Account)
        .where(Account.id.in_(ids))
        .order_by(Account.id)
        .with_for_update()
    ).all()

    if len(accounts) != len(ids):
        raise ReviewError("A transaction account no longer exists.")

    for account in accounts:
        if (
            not account.is_sandbox
            or account.is_system_clearing
            or account.owner_id is None
            or account.currency != tx.currency
        ):
            raise ReviewError("This is not a valid sandbox transaction.")
        if account.owner_id == reviewer_id:
            raise ReviewError("You cannot review your own transaction.", 403)

    by_id = {account.id: account for account in accounts}
    return by_id.get(tx.source_account_id), by_id[tx.destination_account_id]


def resolve_review(
    db: Session,
    review_id: UUID,
    reviewer_id: UUID,
    decision: Literal["approve", "reject"],
    notes: str,
) -> tuple[Review, Transaction]:
    """Lock, validate, and settle the existing transaction in one commit."""
    notes = notes.strip()
    if decision not in ("approve", "reject") or not 1 <= len(notes) <= 500:
        raise ReviewError("A valid decision and reason are required.", 422)

    try:
        review = db.scalar(
            select(Review).where(Review.id == review_id).with_for_update()
        )
        if review is None:
            raise ReviewError("Review not found.", 404)

        tx = db.scalar(
            select(Transaction)
            .where(Transaction.id == review.transaction_id)
            .with_for_update()
        )
        if tx is None:
            raise ReviewError("Transaction not found.", 404)

        # a second admin cannot settle the same transaction twice
        if review.status != "pending" or tx.status != TxStatus.UNDER_REVIEW:
            raise ReviewError("This review has already been resolved.")

        source, destination = _lock_customer_accounts(db, tx, reviewer_id)

        if db.scalar(
            select(LedgerEntry.id)
            .where(LedgerEntry.transaction_id == tx.id)
            .limit(1)
        ) is not None:
            raise ReviewError("This held transaction already has ledger entries.")

        original = db.scalar(
            select(RiskAssessment)
            .where(
                RiskAssessment.transaction_id == tx.id,
                RiskAssessment.decision == RiskDecision.REVIEW,
            )
            .order_by(RiskAssessment.created_at.desc(), RiskAssessment.id.desc())
            .limit(1)
        )
        if original is None:
            raise ReviewError("The original risk assessment is missing.")

        if decision == "approve":
            # only override a soft review flag; never bypass hard limits
            result = evaluate_transaction_risk(db, tx, persist_outcome=False)
            if not result.allowed and not decision_requires_review(result):
                raise ReviewError(result.reason_message)

            if tx.tx_type == TxType.DEPOSIT:
                # deposits lock the customer account before the clearing account
                clearing = db.scalars(
                    select(Account)
                    .where(
                        Account.is_system_clearing.is_(True),
                        Account.currency == tx.currency,
                    )
                    .order_by(Account.id)
                    .with_for_update()
                ).all()
                if len(clearing) != 1 or not clearing[0].is_sandbox:
                    raise ReviewError("Exactly one sandbox clearing account is required.")
                source = clearing[0]
            else:
                if source is None or source.cached_balance_cents < tx.amount_cents:
                    raise ReviewError("Insufficient funds to approve this transfer.")

            # reuse the original transaction and create exactly two balanced entries
            assert source is not None
            entries = build_transfer_entries(source.id, destination.id, tx.amount_cents)
            validate_zero_sum_entries(entries)
            posted_at = datetime.now(timezone.utc)
            db.add_all([
                LedgerEntry(
                    transaction_id=tx.id,
                    account_id=entry.account_id,
                    side=entry.side,
                    amount_cents=entry.amount_cents,
                    created_at=posted_at,
                )
                for entry in entries
            ])
            source.cached_balance_cents -= tx.amount_cents
            destination.cached_balance_cents += tx.amount_cents
            tx.status = TxStatus.POSTED
            review.status = "approved"
        else:
            tx.status = TxStatus.REJECTED
            review.status = "rejected"

            # rejected customer retries need a persisted rejection assessment
            # keep private investigation notes out of the customer response
            db.add(RiskAssessment(
                transaction_id=tx.id,
                model_version="manual-review-v1",
                risk_score=original.risk_score,
                decision=RiskDecision.REJECT,
                reason_code="manual_review_rejected",
                reason_message="Transaction rejected by manual review.",
                triggered_rules_json="[]",
            ))

        review.reviewer_id = reviewer_id
        review.decision_notes = notes
        review.resolved_at = datetime.now(timezone.utc)

        db.add(AuditLog(
            actor_user_id=reviewer_id,
            action=f"transaction.review.{review.status}",
            entity_type="transaction",
            entity_id=str(tx.id),
            metadata_json=json.dumps({
                "review_id": str(review.id),
                "decision": decision,
                "notes": notes,
                "transaction_status": tx.status.value,
            }),
        ))

        db.commit()
        db.refresh(review)
        db.refresh(tx)
        return review, tx
    except Exception:
        db.rollback()
        raise
