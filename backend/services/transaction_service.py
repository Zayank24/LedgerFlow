"""Atomic deposit and transfer operations for the transaction API."""

import hashlib
import json
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.enums import EntrySide, RiskDecision as RiskDisposition, TxStatus, TxType
from backend.core.integrity import (
    ProposedEntry,
    build_transfer_entries,
    validate_zero_sum_entries,
)
from backend.core.risk_config import RiskDecision
from backend.models.accounts import Account
from backend.models.ledger import IdempotencyRecord, LedgerEntry, Transaction
from backend.models.risk import RiskAssessment
from backend.schemas.transactions import (
    DepositRequest,
    TransactionRead,
    TransferRequest,
)
from backend.services.risk_service import (
    decision_requires_review,
    evaluate_transaction_risk,
)


class IdempotencyConflictError(Exception):
    """Raised when an idempotency key is reused for a different request."""


class AccountNotFoundError(Exception):
    """Raised when an account required for a transaction does not exist."""


class AccountRestrictedError(Exception):
    """Raised when account ownership or status prevents a transaction."""


class InsufficientFundsError(Exception):
    """Raised when the source account cannot cover a transfer."""


class RiskRejectedError(Exception):
    """Raised after a rejected risk decision has been durably recorded."""

    _FORBIDDEN_CODES = frozenset(
        {
            "account_status_disallowed",
            "unsupported_account_status",
        }
    )

    def __init__(self, reason_code: str, reason_message: str) -> None:
        self.reason_code = reason_code
        self.reason_message = reason_message
        self.status_code = 403 if reason_code in self._FORBIDDEN_CODES else 422
        super().__init__(reason_message)


def _request_hash(operation: TxType, payload: BaseModel) -> str:
    """Hash normalized request data without the idempotency key itself."""
    request_data = payload.model_dump(
        mode="json",
        exclude={"idempotency_key"},
    )
    canonical_request = json.dumps(
        {"operation": operation.value, "request": request_data},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()


def _to_read(transaction: Transaction) -> TransactionRead:
    """Project the persisted transaction fields into the API response schema."""
    return TransactionRead(
        id=transaction.id,
        tx_type=transaction.tx_type,
        status=transaction.status,
        source_account_id=transaction.source_account_id,
        destination_account_id=transaction.destination_account_id,
        currency=transaction.currency,
        amount_cents=transaction.amount_cents,
        idempotency_key=transaction.idempotency_key,
    )


def _lookup_replay(
    db: Session,
    scope: str,
    key: str,
    request_hash: str,
) -> TransactionRead | None:
    """Return the stored result for a matching key or reject key reuse."""
    record = db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.scope == scope,
            IdempotencyRecord.key == key,
        )
    )

    if record is not None:
        if record.request_hash != request_hash:
            raise IdempotencyConflictError(
                "Idempotency key was already used for a different request."
            )
        if record.transaction_id is None:
            raise RuntimeError("Idempotency record has no transaction result.")

        transaction = db.get(Transaction, record.transaction_id)
        if transaction is None:
            raise RuntimeError("Idempotency record references a missing transaction.")
        if transaction.status == TxStatus.REJECTED:
            assessment = db.scalar(
                select(RiskAssessment)
                .where(
                    RiskAssessment.transaction_id == transaction.id,
                    RiskAssessment.decision == RiskDisposition.REJECT,
                    RiskAssessment.reason_code.is_not(None),
                    RiskAssessment.reason_message.is_not(None),
                )
                .order_by(RiskAssessment.created_at.desc())
                .limit(1)
            )
            if assessment is None:
                raise RuntimeError(
                    "Rejected transaction has no persisted risk decision details."
                )
            raise RiskRejectedError(
                assessment.reason_code,
                assessment.reason_message,
            )
        return _to_read(transaction)

    # Transaction.idempotency_key is globally unique in the current schema.
    # Refuse cross-scope collisions rather than leaking another user's result.
    transaction = db.scalar(
        select(Transaction).where(Transaction.idempotency_key == key)
    )
    if transaction is not None:
        raise IdempotencyConflictError(
            "Idempotency key has already been used."
        )

    return None


def _save_idempotency_record(
    db: Session,
    scope: str,
    key: str,
    request_hash: str,
    transaction: Transaction,
) -> None:
    """Persist the idempotency record alongside its transaction."""
    db.add(
        IdempotencyRecord(
            key=key,
            scope=scope,
            request_hash=request_hash,
            transaction_id=transaction.id,
        )
    )


def _entries_from_proposals(
    transaction_id: UUID,
    entries: list[ProposedEntry],
) -> list[LedgerEntry]:
    """Convert validated ledger proposals into rows linked to a transaction."""
    return [
        LedgerEntry(
            transaction_id=transaction_id,
            account_id=entry.account_id,
            side=entry.side,
            amount_cents=entry.amount_cents,
        )
        for entry in entries
    ]


def _create_transaction(
    db: Session,
    operation: TxType,
    payload: DepositRequest | TransferRequest,
    source_account_id: UUID | None,
    destination_account_id: UUID,
) -> Transaction:
    """Create the transaction row needed to attach a risk assessment."""
    transaction = Transaction(
        tx_type=operation,
        status=TxStatus.PENDING,
        currency=payload.currency,
        amount_cents=payload.amount_cents,
        source_account_id=source_account_id,
        destination_account_id=destination_account_id,
        idempotency_key=payload.idempotency_key,
    )
    db.add(transaction)
    db.flush()
    return transaction


def _finish_risk_decision(
    db: Session,
    user_id: UUID,
    payload: DepositRequest | TransferRequest,
    request_hash: str,
    transaction: Transaction,
    decision: RiskDecision,
) -> TransactionRead | None:
    """Persist review or rejection outcomes without posting ledger entries."""
    if decision.allowed:
        return None

    pending_review = decision_requires_review(decision)
    if pending_review:
        transaction.status = TxStatus.UNDER_REVIEW
    else:
        transaction.status = TxStatus.REJECTED

    _save_idempotency_record(
        db,
        scope=str(user_id),
        key=payload.idempotency_key,
        request_hash=request_hash,
        transaction=transaction,
    )
    db.commit()

    if not pending_review:
        raise RiskRejectedError(decision.reason_code, decision.reason_message)
    return _to_read(transaction)


def _finish_transaction(
    db: Session,
    user_id: UUID,
    payload: DepositRequest | TransferRequest,
    request_hash: str,
    transaction: Transaction,
    entries: list[ProposedEntry],
) -> TransactionRead:
    """Persist posted ledger rows and the result record, then commit."""
    validate_zero_sum_entries(entries)
    transaction.status = TxStatus.POSTED
    db.add_all(_entries_from_proposals(transaction.id, entries))
    _save_idempotency_record(
        db,
        scope=str(user_id),
        key=payload.idempotency_key,
        request_hash=request_hash,
        transaction=transaction,
    )
    db.commit()
    return _to_read(transaction)


def _recover_after_integrity_error(
    db: Session,
    user_id: UUID,
    key: str,
    request_hash: str,
) -> TransactionRead | None:
    """Roll back a failed flush and recover a concurrently committed retry."""
    db.rollback()
    return _lookup_replay(db, str(user_id), key, request_hash)


def create_deposit(
    db: Session,
    user_id: UUID,
    payload: DepositRequest,
) -> TransactionRead:
    """Post a balanced simulated deposit to an account owned by the user.

    The clearing account supplies the balancing ledger leg but is hidden from
    the transaction's public source-account field.
    """
    scope = str(user_id)
    request_hash = _request_hash(TxType.DEPOSIT, payload)

    try:
        replay = _lookup_replay(
            db, scope, payload.idempotency_key, request_hash
        )
        if replay is not None:
            return replay

        destination = db.scalar(
            select(Account)
            .where(Account.id == payload.destination_account_id)
            .with_for_update()
        )
        if destination is None:
            raise AccountNotFoundError("Destination account not found.")

        # A retry may have waited for the destination lock while the first
        # request committed; replay before checking account state again.
        replay = _lookup_replay(db, scope, payload.idempotency_key, request_hash)
        if replay is not None:
            return replay

        if destination.owner_id != user_id:
            raise AccountRestrictedError(
                "Destination account is not owned by the authenticated user."
            )

        if destination.currency != payload.currency:
            raise AccountRestrictedError(
                "Deposit currency does not match the destination account."
            )

        clearing_accounts = db.scalars(
            select(Account)
            .where(
                Account.is_system_clearing.is_(True),
                Account.currency == payload.currency,
            )
            .order_by(Account.id)
            .with_for_update()
        ).all()
        if not clearing_accounts:
            raise RuntimeError(
                f"No system clearing account is configured for {payload.currency}."
            )
        if len(clearing_accounts) != 1:
            raise RuntimeError(
                f"Expected one system clearing account for {payload.currency}; "
                f"found {len(clearing_accounts)}."
            )
        clearing = clearing_accounts[0]

        # Require one clearing account per currency to keep the balancing leg deterministic.
        proposals = [
            ProposedEntry(
                account_id=clearing.id,
                side=EntrySide.DEBIT,
                amount_cents=-payload.amount_cents,
            ),
            ProposedEntry(
                account_id=destination.id,
                side=EntrySide.CREDIT,
                amount_cents=payload.amount_cents,
            ),
        ]
        validate_zero_sum_entries(proposals)

        transaction = _create_transaction(
            db,
            TxType.DEPOSIT,
            payload,
            source_account_id=None,
            destination_account_id=destination.id,
        )
        decision = evaluate_transaction_risk(db, transaction)
        risk_result = _finish_risk_decision(
            db,
            user_id,
            payload,
            request_hash,
            transaction,
            decision,
        )
        if risk_result is not None:
            return risk_result

        clearing.cached_balance_cents -= payload.amount_cents
        destination.cached_balance_cents += payload.amount_cents
        return _finish_transaction(
            db,
            user_id,
            payload,
            request_hash,
            transaction,
            entries=proposals,
        )
    except IntegrityError:
        replay = _recover_after_integrity_error(
            db, user_id, payload.idempotency_key, request_hash
        )
        if replay is not None:
            return replay
        raise
    except Exception:
        db.rollback()
        raise


def create_transfer(
    db: Session,
    user_id: UUID,
    payload: TransferRequest,
) -> TransactionRead:
    """Atomically transfer funds between accounts and return the posted result.

    Account rows are locked in UUID order so concurrent transfers acquire locks
    consistently and reduce the chance of deadlocks.
    """
    scope = str(user_id)
    request_hash = _request_hash(TxType.TRANSFER, payload)

    try:
        replay = _lookup_replay(
            db, scope, payload.idempotency_key, request_hash
        )
        if replay is not None:
            return replay

        # Sort IDs before both constructing the query and acquiring row locks.
        account_ids = sorted(
            {payload.source_account_id, payload.destination_account_id}
        )
        accounts = db.scalars(
            select(Account)
            .where(Account.id.in_(account_ids))
            .order_by(Account.id)
            .with_for_update()
        ).all()
        accounts_by_id = {account.id: account for account in accounts}

        # A retry may have waited for these row locks while its first attempt committed.
        replay = _lookup_replay(db, scope, payload.idempotency_key, request_hash)
        if replay is not None:
            return replay

        source = accounts_by_id.get(payload.source_account_id)
        destination = accounts_by_id.get(payload.destination_account_id)
        if source is None or destination is None:
            raise AccountNotFoundError("Source or destination account not found.")
        if source.owner_id != user_id:
            raise AccountRestrictedError(
                "Source account is not owned by the authenticated user."
            )

        if source.currency != payload.currency or destination.currency != payload.currency:
            raise AccountRestrictedError(
                "Transfer currency must match both account currencies."
            )

        proposals = build_transfer_entries(
            source.id,
            destination.id,
            payload.amount_cents,
        )
        validate_zero_sum_entries(proposals)

        transaction = _create_transaction(
            db,
            TxType.TRANSFER,
            payload,
            source_account_id=source.id,
            destination_account_id=destination.id,
        )
        decision = evaluate_transaction_risk(db, transaction)
        risk_result = _finish_risk_decision(
            db,
            user_id,
            payload,
            request_hash,
            transaction,
            decision,
        )
        if risk_result is not None:
            return risk_result

        if source.cached_balance_cents < payload.amount_cents:
            raise InsufficientFundsError("Insufficient funds for this transfer.")

        source.cached_balance_cents -= payload.amount_cents
        destination.cached_balance_cents += payload.amount_cents
        return _finish_transaction(
            db,
            user_id,
            payload,
            request_hash,
            transaction,
            entries=proposals,
        )
    except IntegrityError:
        replay = _recover_after_integrity_error(
            db, user_id, payload.idempotency_key, request_hash
        )
        if replay is not None:
            return replay
        raise
    except Exception:
        db.rollback()
        raise