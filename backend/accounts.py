"""Sandbox account API and ownership queries.

Main use: create accounts and calculate balances from posted ledger entries.
backend/main.py registers this router. It depends on backend/auth.py for the
current user and backend/models/accounts.py plus backend/models/ledger.py for
account and transaction data. frontend/app/page.tsx is its primary client.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, func

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import AccountStatus, TxStatus
from backend.db import create_session
from backend.models.accounts import Account, User, Verification
from backend.models.ledger import LedgerEntry, Transaction
from dataclasses import asdict
from backend.core.risk_config import risk_settings



router = APIRouter(
    prefix="/accounts",
    tags=["Accounts"]
)


# request fields for creating a sandbox account
class AccountCreate(BaseModel):
    currency: Literal["CAD"] = "CAD"

# return account permissions and limits from the risk configuration
class AccountPermissions(BaseModel):
    allow_deposit: bool
    allow_transfer: bool
    allow_withdraw: bool
    max_deposit_cents: int | None
    max_transfer_cents: int | None
    max_withdraw_cents: int | None
    daily_volume_cap_cents: int | None

# account data exposed to API clients
class AccountRead(BaseModel):
    id: UUID
    currency: str
    status: AccountStatus
    balance_cents: int
    created_at: datetime
    permissions: AccountPermissions


# include the actual risk policy with each account
def serialize_account(account, balance):
    policy = risk_settings.policy_for(account.status)

    return AccountRead(
        id=account.id,
        currency=account.currency,
        status=account.status,
        balance_cents=int(balance),
        created_at=account.created_at,
        permissions=AccountPermissions(**asdict(policy))
    )


# build a query for sandbox accounts owned by the current user
def owned_accounts_query(user_id: UUID):
    # Correlate one posted ledger sum to each account; coalesce makes a zero-balance account return 0.
    balance = (
        select(
            func.coalesce(
                func.sum(LedgerEntry.amount_cents), 0
            )
        )
        .join(
            Transaction,
            Transaction.id == LedgerEntry.transaction_id
        )
        .where(
            LedgerEntry.account_id == Account.id,
            Transaction.status == TxStatus.POSTED
        )
        .correlate(Account)
        .scalar_subquery()
    )

    return select(Account, balance).where(
        Account.owner_id == user_id,
        # Exclude system clearing accounts and only expose sandbox accounts in this API.
        Account.is_system_clearing.is_(False),
        Account.is_sandbox.is_(True)
    )


# create a sandbox account based on the user's verification status
@router.post("", status_code=201, response_model=AccountRead)
def create_account(
    data: AccountCreate,
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:

        # lock the user so account creation and approval dont conflict
        owner = session.scalar(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
        )

        if owner is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid user"
            )

        verification_status = session.scalar(
            select(Verification.status)
            .where(Verification.user_id == user.id)
            .order_by(
                Verification.created_at.desc(),
                Verification.id.desc()
            )
            .limit(1)
        )

        # new accounts inherit the customer's identity status
        status = (
            AccountStatus.VERIFIED
            if verification_status == "approved"
            else AccountStatus.UNVERIFIED
        )

        account = Account(
            owner_id=user.id,
            currency=data.currency,
            status=status,
            is_sandbox=True,
            is_system_clearing=False,
            cached_balance_cents=0
        )

        session.add(account)
        session.commit()
        session.refresh(account)

        return serialize_account(account, 0)

# return all sandbox accounts owned by the current user
@router.get("", response_model=list[AccountRead])
def list_accounts(
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:
        rows = session.execute(
            owned_accounts_query(user.id)
            .order_by(Account.created_at)
        ).all()

        return [
            serialize_account(account, balance)
            for account, balance in rows
        ]


# return one owned account and its posted ledger balance
@router.get("/{account_id}/balance", response_model=AccountRead)
def get_balance(
    account_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:

        row = session.execute(
            owned_accounts_query(user.id)
            .where(Account.id == account_id)
        ).one_or_none()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Account not found"
            )

        account, balance = row

        return serialize_account(account, balance)