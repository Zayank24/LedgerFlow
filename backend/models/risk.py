"""SQLAlchemy models for risk decisions, manual reviews, audit, and reconciliation."""

from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.enums import RiskDecision
from backend.db.base import Base


# risk assessment class containing the transaction risk score and decision
class RiskAssessment(Base):
    __tablename__ = "risk_assessments"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    transaction_id: Mapped[UUID] = mapped_column(ForeignKey("transactions.id"), index=True)
    model_version: Mapped[str] = mapped_column(String(64), default="rules-only-v0")
    risk_score: Mapped[float] = mapped_column()
    decision: Mapped[RiskDecision] = mapped_column(Enum(RiskDecision))
    reason_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reason_message: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    triggered_rules_json: Mapped[str] = mapped_column(String(2000), default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# review class containing the manual review status and resolution for a transaction
# max 1 review per transaction
class Review(Base):
    __tablename__ = "reviews"
    
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    transaction_id: Mapped[UUID] = mapped_column(ForeignKey("transactions.id"), unique=True, index=True)
    reviewer_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    decision_notes: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# audit log class containing an immutable record of actions performed by users
class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_user_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(128), index=True)
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str] = mapped_column(String(128))
    metadata_json: Mapped[str] = mapped_column(String(4000), default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# reconciliation run class containing the results of a ledger balance verification
class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    discrepancy_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    checked_accounts: Mapped[int] = mapped_column(default=0)
    mismatched_accounts: Mapped[int] = mapped_column(default=0)
    report_json: Mapped[str] = mapped_column(String(4000), default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())