"""Transaction history API for sandbox accounts.

Main use: return recent incoming, outgoing, and internal transactions for the
authenticated user. backend/main.py registers this router and it uses
backend/auth.py for authentication plus account and ledger models. The
frontend transaction history component consumes this endpoint.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, or_

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import TxType, TxStatus
from backend.db import create_session
from backend.models.accounts import Account
from backend.models.ledger import Transaction


router = APIRouter(
    prefix="/transactions",
    tags=["Transactions"]
)


# transaction history fields returned to the requesting user
class TransactionHistoryRead(BaseModel):
    id: UUID
    tx_type: TxType
    status: TxStatus
    amount_cents: int
    currency: str
    direction: Literal["incoming", "outgoing", "internal"]
    source_account_id: UUID | None
    destination_account_id: UUID | None
    created_at: datetime


# list recent transactions that involve any account owned by the user
@router.get(
    "/history",
    response_model=list[TransactionHistoryRead]
)
def transaction_history(
    limit: int = Query(default=50, ge=1, le=100),
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:

        # Restrict the response to customer-owned sandbox accounts, excluding system accounts.
        owned_ids = set(
            session.scalars(
                select(Account.id).where(
                    Account.owner_id == user.id,
                    Account.is_sandbox.is_(True),
                    Account.is_system_clearing.is_(False)
                )
            ).all()
        )

        if not owned_ids:
            return []

        transactions = session.scalars(
            select(Transaction)
            .where(
                or_(
                    Transaction.source_account_id.in_(owned_ids),
                    Transaction.destination_account_id.in_(owned_ids)
                )
            )
            .order_by(
                Transaction.created_at.desc(),
                Transaction.id.desc()
            )
            .limit(limit)
        ).all()

        results = []

        for tx in transactions:

            outgoing = tx.source_account_id in owned_ids
            incoming = tx.destination_account_id in owned_ids

            # Direction describes the transaction relative to the current user's accounts.
            if outgoing and incoming:
                direction = "internal"
            elif incoming:
                direction = "incoming"
            else:
                direction = "outgoing"

            results.append(
                TransactionHistoryRead(
                    id=tx.id,
                    tx_type=tx.tx_type,
                    status=tx.status,
                    amount_cents=tx.amount_cents,
                    currency=tx.currency,
                    direction=direction,
                    source_account_id=(
                        tx.source_account_id if outgoing else None
                    ),
                    destination_account_id=(
                        tx.destination_account_id if incoming else None
                    ),
                    created_at=tx.created_at
                )
            )

        return results