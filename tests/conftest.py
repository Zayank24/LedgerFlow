"""Pytest setup that makes the repository's backend package importable."""

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import AccountStatus
from backend.models import Account


@pytest.fixture(scope="module")
def seed_clearing_account():
    """Return a helper that ensures a currency-specific clearing account exists."""

    def seed(db: Session, currency: str = "CAD") -> Account:
        account = db.scalar(
            select(Account)
            .where(
                Account.is_system_clearing.is_(True),
                Account.currency == currency,
            )
            .limit(1)
        )
        if account is not None:
            return account

        account = Account(
            owner_id=None,
            currency=currency,
            status=AccountStatus.VERIFIED,
            is_system_clearing=True,
            is_sandbox=True,
            cached_balance_cents=0,
        )
        db.add(account)
        db.flush()
        return account

    return seed
