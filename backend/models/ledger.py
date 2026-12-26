"""SQLAlchemy models for transactions, double-entry rows, and idempotency records.

Account references come from backend/models/accounts.py; transaction processing
and ledger validation are implemented in backend/services/transaction_service.py.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Enum, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.enums import EntrySide, TxStatus, TxType
from backend.db.base import Base

# represents a financial transaction and its database constraints.
class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tx_type: Mapped[TxType] = mapped_column(Enum(TxType), index=True)
    status: Mapped[TxStatus] = mapped_column(Enum(TxStatus), default=TxStatus.PENDING, index=True)
    currency: Mapped[str] = mapped_column(String(3), default="CAD")
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    source_account_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    destination_account_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="transaction")

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="positive_amount_cents"),
    )

# individual double-entry leg for a transaction and account.
class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    transaction_id: Mapped[UUID] = mapped_column(ForeignKey("transactions.id"), index=True)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"), index=True)
    side: Mapped[EntrySide] = mapped_column(Enum(EntrySide))
    # Signed integer cents: negative for outflow/debit-from-asset, positive for inflow
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    transaction: Mapped[Transaction] = relationship(back_populates="entries")

# stores completed idempotency operations to prevent duplicate transaction posting.
class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(128))
    transaction_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("key", "scope", name="idempotency_key_scope"),
    )