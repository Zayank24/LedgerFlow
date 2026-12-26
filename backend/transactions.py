"""Authenticated deposit and transfer endpoints.

The router delegates posting to backend/services/transaction_service.py and
converts domain failures into HTTP responses consumed by the frontend.
"""

from collections.abc import Callable, Generator

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.integrity import LedgerIntegrityError
from backend.db import create_session
from backend.schemas.transactions import (
    DepositRequest,
    TransactionRead,
    TransferRequest,
)
from backend.services.transaction_service import (
    AccountNotFoundError,
    AccountRestrictedError,
    IdempotencyConflictError,
    InsufficientFundsError,
    create_deposit,
    create_transfer,
)


router = APIRouter(prefix="/transactions", tags=["transactions"])


def get_db_session() -> Generator[Session, None, None]:
    """Provide one request-scoped SQLAlchemy session and always close it."""
    with create_session() as session:
        yield session


def _execute_transaction(
    db: Session,
    operation: Callable[[], TransactionRead],
) -> TransactionRead:
    """Run a posting operation and translate its domain errors to HTTP."""
    try:
        return operation()
    except (IdempotencyConflictError, IntegrityError) as exc:
        db.rollback()
        detail = (
            str(exc)
            if isinstance(exc, IdempotencyConflictError)
            else "Transaction conflicts with an existing database record."
        )
        raise HTTPException(status_code=409, detail=detail) from exc
    except AccountNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AccountRestrictedError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (InsufficientFundsError, LedgerIntegrityError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/deposit",
    response_model=TransactionRead,
    status_code=201,
)
def deposit(
    payload: DepositRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db_session),
) -> TransactionRead:
    """Post a simulated deposit to the authenticated user's account."""
    return _execute_transaction(
        db,
        lambda: create_deposit(db, user.id, payload),
    )


@router.post(
    "/transfer",
    response_model=TransactionRead,
    status_code=201,
)
def transfer(
    payload: TransferRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db_session),
) -> TransactionRead:
    """Post an atomic transfer initiated by the authenticated user."""
    return _execute_transaction(
        db,
        lambda: create_transfer(db, user.id, payload),
    )
