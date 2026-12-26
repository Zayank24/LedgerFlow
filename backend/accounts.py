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
from backend.models.accounts import Account
from backend.models.ledger import LedgerEntry, Transaction



router = APIRouter(
    prefix="/accounts",
    tags=["Accounts"]
)


# request fields for creating a sandbox account
class AccountCreate(BaseModel):
    currency: Literal["CAD"] = "CAD"


# account data exposed to API clients
class AccountRead(BaseModel):
    id: UUID
    currency: str
    status: AccountStatus
    balance_cents: int
    created_at: datetime


# convert an account and computed balance into the response shape
def serialize_account(account, balance):
    return AccountRead(
        id=account.id,
        currency=account.currency,
        status=account.status,
        balance_cents=int(balance),
        created_at=account.created_at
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


# create an unverified sandbox account for the current user
@router.post("", status_code=201, response_model=AccountRead)
def create_account(
    data: AccountCreate,
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:
        account = Account(
            owner_id=user.id,
            currency=data.currency,
            status=AccountStatus.UNVERIFIED,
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