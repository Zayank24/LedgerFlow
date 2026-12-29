import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.auth import AuthenticatedUser, require_admin
from backend.core.enums import AccountStatus, TxStatus
from backend.db import create_session
from backend.models.accounts import Account, User, Verification
from backend.models.ledger import Transaction
from backend.models.risk import AuditLog, Review, RiskAssessment


router = APIRouter(
    prefix="/admin",
    tags=["Administration"]
)


class AccountDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    notes: str = Field(min_length=1, max_length=500)


class AdminAccountRead(BaseModel):
    id: UUID
    email: str
    status: AccountStatus
    currency: str


class RiskReviewRead(BaseModel):
    id: UUID
    transaction_id: UUID
    tx_type: str
    amount_cents: int
    currency: str
    status: str
    risk_score: float | None
    reason_code: str | None
    reason_message: str | None
    created_at: datetime


# return customer sandbox accounts for admin management
@router.get("/accounts", response_model=list[AdminAccountRead])
def list_admin_accounts(
    admin: AuthenticatedUser = Depends(require_admin)
):
    with create_session() as session:
        rows = session.execute(
            select(Account, User.email)
            .join(User, User.id == Account.owner_id)
            .where(
                Account.is_sandbox.is_(True),
                Account.is_system_clearing.is_(False)
            )
            .order_by(Account.created_at.desc())
            .limit(200)
        ).all()

        return [
            AdminAccountRead(
                id=account.id,
                email=email,
                status=account.status,
                currency=account.currency
            )
            for account, email in rows
        ]


# shared logic for freezing and unfreezing accounts
def change_account_freeze(
    account_id,
    freeze,
    notes,
    admin
):
    with create_session() as session:
        owner_id = session.scalar(
            select(Account.owner_id)
            .where(
                Account.id == account_id,
                Account.is_sandbox.is_(True),
                Account.is_system_clearing.is_(False)
            )
        )

        if owner_id is None:
            raise HTTPException(
                status_code=404,
                detail="Account not found"
            )

        if owner_id == admin.id:
            raise HTTPException(
                status_code=403,
                detail="Cannot manage your own account"
            )

        # lock the owner first to avoid conflicting with verification
        owner = session.scalar(
            select(User)
            .where(User.id == owner_id)
            .with_for_update()
        )

        account = session.scalar(
            select(Account)
            .where(
                Account.id == account_id,
                Account.owner_id == owner_id,
                Account.is_sandbox.is_(True),
                Account.is_system_clearing.is_(False)
            )
            .with_for_update()
        )

        if account is None or owner is None:
            raise HTTPException(
                status_code=404,
                detail="Account not found"
            )

        old_status = account.status

        if freeze:
            if old_status in [
                AccountStatus.FROZEN,
                AccountStatus.CLOSED
            ]:
                raise HTTPException(
                    status_code=409,
                    detail="Account cannot be frozen"
                )

            new_status = AccountStatus.FROZEN

        else:
            if old_status != AccountStatus.FROZEN:
                raise HTTPException(
                    status_code=409,
                    detail="Account is not frozen"
                )

            # recover the status from the previous manual freeze
            last_action = session.scalar(
                select(AuditLog)
                .where(
                    AuditLog.entity_type == "account",
                    AuditLog.entity_id == str(account.id),
                    AuditLog.action.in_([
                        "account.frozen",
                        "account.unfrozen"
                    ])
                )
                .order_by(
                    AuditLog.created_at.desc(),
                    AuditLog.id.desc()
                )
                .limit(1)
            )

            if (
                last_action is None
                or last_action.action != "account.frozen"
            ):
                raise HTTPException(
                    status_code=409,
                    detail="No manual freeze record found. Risk review required."
                )

            try:
                metadata = json.loads(last_action.metadata_json)
                new_status = AccountStatus(metadata["old_status"])
            except (ValueError, KeyError, TypeError):
                raise HTTPException(
                    status_code=409,
                    detail="Previous account status unavailable"
                )

            if new_status not in [
                AccountStatus.UNVERIFIED,
                AccountStatus.VERIFIED,
                AccountStatus.UNDER_REVIEW
            ]:
                raise HTTPException(
                    status_code=409,
                    detail="Previous account status cannot be restored"
                )

            # check if identity verification was approved while frozen
            if new_status == AccountStatus.UNVERIFIED:
                verification_status = session.scalar(
                    select(Verification.status)
                    .where(Verification.user_id == owner_id)
                    .order_by(
                        Verification.created_at.desc(),
                        Verification.id.desc()
                    )
                    .limit(1)
                )

                if verification_status == "approved":
                    new_status = AccountStatus.VERIFIED

        account.status = new_status

        # record the admin action and previous account status
        session.add(
            AuditLog(
                actor_user_id=admin.id,
                action=(
                    "account.frozen"
                    if freeze
                    else "account.unfrozen"
                ),
                entity_type="account",
                entity_id=str(account.id),
                metadata_json=json.dumps({
                    "old_status": old_status.value,
                    "new_status": new_status.value,
                    "notes": notes
                })
            )
        )

        session.commit()
        session.refresh(account)

        return AdminAccountRead(
            id=account.id,
            email=owner.email,
            status=account.status,
            currency=account.currency
        )


@router.post(
    "/accounts/{account_id}/freeze",
    response_model=AdminAccountRead
)
def freeze_account(
    account_id: UUID,
    data: AccountDecision,
    admin: AuthenticatedUser = Depends(require_admin)
):
    return change_account_freeze(
        account_id, True, data.notes, admin
    )


@router.post(
    "/accounts/{account_id}/unfreeze",
    response_model=AdminAccountRead
)
def unfreeze_account(
    account_id: UUID,
    data: AccountDecision,
    admin: AuthenticatedUser = Depends(require_admin)
):
    return change_account_freeze(
        account_id, False, data.notes, admin
    )


# show transactions that are awaiting manual risk review
@router.get("/reviews", response_model=list[RiskReviewRead])
def risk_review_queue(
    admin: AuthenticatedUser = Depends(require_admin)
):
    with create_session() as session:

        # only use the latest risk assessment for each transaction
        latest_assessment = (
            select(RiskAssessment.id)
            .where(
                RiskAssessment.transaction_id == Transaction.id
            )
            .order_by(
                RiskAssessment.created_at.desc(),
                RiskAssessment.id.desc()
            )
            .limit(1)
            .correlate(Transaction)
            .scalar_subquery()
        )

        rows = session.execute(
            select(Review, Transaction, RiskAssessment)
            .join(
                Transaction,
                Transaction.id == Review.transaction_id
            )
            .outerjoin(
                RiskAssessment,
                RiskAssessment.id == latest_assessment
            )
            .where(
                Review.status == "pending",
                Transaction.status == TxStatus.UNDER_REVIEW
            )
            .order_by(Review.created_at)
            .limit(100)
        ).all()

        return [
            RiskReviewRead(
                id=review.id,
                transaction_id=tx.id,
                tx_type=tx.tx_type,
                amount_cents=tx.amount_cents,
                currency=tx.currency,
                status=review.status,
                risk_score=assessment.risk_score if assessment else None,
                reason_code=assessment.reason_code if assessment else None,
                reason_message=assessment.reason_message if assessment else None,
                created_at=review.created_at
            )
            for review, tx, assessment in rows
        ]