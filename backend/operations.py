"""Admin operations, investigations, and advisory model predictions."""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from backend.auth import AuthenticatedUser, require_admin
from backend.core.enums import RiskDecision, TxStatus, TxType
from backend.core.risk_config import risk_settings
from backend.models.accounts import Account, User
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import Review, RiskAssessment
from backend.services.review_service import ReviewError, resolve_review
from backend.services.risk_service import _prior_posted_volume, _prior_transaction_count
from backend.transactions import get_db_session


router = APIRouter(prefix="/admin/operations", tags=["Operations"])
logger = logging.getLogger(__name__)

CaseStatus = Literal["all", "pending", "approved", "rejected", "auto_rejected"]
TransactionType = Literal["all", "deposit", "transfer"]


class CaseRead(BaseModel):
    transaction_id: UUID
    review_id: UUID | None
    tx_type: str
    transaction_status: str
    case_status: str
    amount_cents: int
    currency: str
    risk_score: float
    reason_code: str | None
    reason_message: str | None
    model_version: str
    created_at: datetime
    resolved_at: datetime | None


class CaseList(BaseModel):
    items: list[CaseRead]
    total: int
    counts: dict[str, int]


class AccountSnapshot(BaseModel):
    id: UUID
    email: str | None
    status: str
    currency: str
    balance_cents: int


class EntryRead(BaseModel):
    account_id: UUID
    side: str
    amount_cents: int
    created_at: datetime


class AssessmentRead(BaseModel):
    decision: str
    model_version: str
    risk_score: float
    reason_code: str | None
    reason_message: str | None
    triggered_rules: list[str]
    created_at: datetime


class PredictionRead(BaseModel):
    account_id: UUID
    account_role: str
    available: bool
    message: str | None = None
    model_name: str | None = None
    predicted_label: str | None = None
    fraud_score: float | None = None
    probabilities: dict[str, float] | None = None
    features: dict[str, str | int | bool] | None = None


class InvestigationRead(CaseRead):
    source: AccountSnapshot | None
    destination: AccountSnapshot
    reviewer_id: UUID | None
    decision_notes: str | None
    assessments: list[AssessmentRead]
    entries: list[EntryRead]
    predictions: list[PredictionRead]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    notes: str = Field(min_length=1, max_length=500)


class DecisionRead(BaseModel):
    transaction_id: UUID
    review_id: UUID
    case_status: str
    transaction_status: str


def _case_status():
    return case((Review.id.is_(None), "auto_rejected"), else_=Review.status)


def _case_query():
    # keep the original risk assessment even after a manual rejection
    original_id = (
        select(RiskAssessment.id)
        .where(
            RiskAssessment.transaction_id == Transaction.id,
            RiskAssessment.decision.in_([RiskDecision.REVIEW, RiskDecision.REJECT]),
            RiskAssessment.model_version != "manual-review-v1",
        )
        .order_by(
            (RiskAssessment.decision == RiskDecision.REVIEW).desc(),
            RiskAssessment.created_at,
            RiskAssessment.id,
        )
        .limit(1)
        .correlate(Transaction)
        .scalar_subquery()
    )
    source = aliased(Account)
    destination = aliased(Account)

    # only expose customer sandbox activity, never clearing accounts
    return (
        select(Transaction, Review, RiskAssessment)
        .join(RiskAssessment, RiskAssessment.id == original_id)
        .outerjoin(Review, Review.transaction_id == Transaction.id)
        .join(destination, destination.id == Transaction.destination_account_id)
        .outerjoin(source, source.id == Transaction.source_account_id)
        .where(
            destination.is_sandbox.is_(True),
            destination.is_system_clearing.is_(False),
            destination.owner_id.is_not(None),
            or_(
                and_(
                    Transaction.tx_type == TxType.DEPOSIT,
                    Transaction.source_account_id.is_(None),
                ),
                and_(
                    Transaction.tx_type == TxType.TRANSFER,
                    source.is_sandbox.is_(True),
                    source.is_system_clearing.is_(False),
                    source.owner_id.is_not(None),
                ),
            ),
            or_(Review.id.is_not(None), Transaction.status == TxStatus.REJECTED),
        )
    )


def _summary(tx, review, assessment) -> CaseRead:
    return CaseRead(
        transaction_id=tx.id,
        review_id=review.id if review else None,
        tx_type=tx.tx_type.value,
        transaction_status=tx.status.value,
        case_status=review.status if review else "auto_rejected",
        amount_cents=tx.amount_cents,
        currency=tx.currency,
        risk_score=assessment.risk_score,
        reason_code=assessment.reason_code,
        reason_message=assessment.reason_message,
        model_version=assessment.model_version,
        created_at=tx.created_at,
        resolved_at=review.resolved_at if review else None,
    )


@router.get("/cases", response_model=CaseList)
def list_cases(
    status: CaseStatus = "all",
    tx_type: TransactionType = "all",
    q: str = Query(default="", max_length=128),
    sort: Literal["newest", "oldest", "risk", "amount"] = "newest",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    base = _case_query()

    # counts cover the whole queue, not just the current page
    grouped = base.with_only_columns(
        _case_status().label("case_status"),
        maintain_column_froms=True,
    ).subquery()
    counts = {
        "pending": 0, "approved": 0, "rejected": 0, "auto_rejected": 0
    }
    for label, count in db.execute(
        select(grouped.c.case_status, func.count()).group_by(grouped.c.case_status)
    ):
        counts[label] = count

    stmt = base
    if status != "all":
        stmt = stmt.where(_case_status() == status)
    if tx_type != "all":
        stmt = stmt.where(Transaction.tx_type == TxType(tx_type))
    if q.strip():
        search = q.strip().lower()
        stmt = stmt.where(or_(
            func.lower(cast(Transaction.id, String)).contains(search, autoescape=True),
            func.lower(RiskAssessment.reason_code).contains(search, autoescape=True),
            func.lower(RiskAssessment.reason_message).contains(search, autoescape=True),
        ))

    count_query = stmt.with_only_columns(
        Transaction.id, maintain_column_froms=True
    ).subquery()
    total = db.scalar(select(func.count()).select_from(count_query)) or 0
    ordering = {
        "newest": Transaction.created_at.desc(),
        "oldest": Transaction.created_at,
        "risk": RiskAssessment.risk_score.desc(),
        "amount": Transaction.amount_cents.desc(),
    }
    rows = db.execute(
        stmt.order_by(ordering[sort], Transaction.id).offset(offset).limit(limit)
    ).all()
    return CaseList(
        items=[_summary(tx, review, assessment) for tx, review, assessment in rows],
        total=total,
        counts=counts,
    )


def _account_snapshot(db: Session, account: Account) -> AccountSnapshot:
    owner = db.get(User, account.owner_id) if account.owner_id else None
    return AccountSnapshot(
        id=account.id,
        email=owner.email if owner else None,
        status=account.status.value,
        currency=account.currency,
        balance_cents=account.cached_balance_cents,
    )


def _prediction(
    db: Session, tx: Transaction, account: Account, account_role: str
) -> PredictionRead:
    # reconstruct the prior activity at transaction time using today's account status
    at = tx.created_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)

    settings = risk_settings
    features = {
        "tx_type": tx.tx_type.value,
        "currency": tx.currency,
        "account_status": account.status.value,
        "amount_cents": tx.amount_cents,
        "is_high_value": tx.amount_cents >= settings.high_value_review_threshold_cents,
        "rolling_24h_volume_cents": _prior_posted_volume(
            db, account.id, tx.id, at - timedelta(hours=24), at
        ),
        "velocity_burst_count": _prior_transaction_count(
            db, account.id, tx.id,
            at - timedelta(seconds=settings.velocity_burst_window_seconds), at
        ),
        "velocity_window_count": _prior_transaction_count(
            db, account.id, tx.id,
            at - timedelta(seconds=settings.velocity_window_seconds), at
        ),
        "burst_window_seconds": settings.velocity_burst_window_seconds,
        "window_seconds": settings.velocity_window_seconds,
    }

    try:
        # day 4 ML is optional until the model branch and artifact are available
        from backend.services.ml_service import predict_transaction_risk

        result = predict_transaction_risk(features)
        return PredictionRead(
            account_id=account.id,
            account_role=account_role,
            available=True,
            model_name=result["model_name"],
            predicted_label=result["predicted_label"],
            fraud_score=result["fraud_score"],
            probabilities=result["probabilities"],
            features=features,
        )
    except (ModuleNotFoundError, FileNotFoundError):
        return PredictionRead(
            account_id=account.id,
            account_role=account_role,
            available=False,
            message="ML pipeline or trained model is not installed.",
            features=features,
        )
    except Exception:
        logger.exception("ML inference failed for transaction %s", tx.id)
        return PredictionRead(
            account_id=account.id,
            account_role=account_role,
            available=False,
            message="Model prediction unavailable. Check backend ML setup.",
            features=features,
        )


def _rules(value: str) -> list[str]:
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    return [item for item in data if isinstance(item, str)] if isinstance(data, list) else []


@router.get("/cases/{transaction_id}", response_model=InvestigationRead)
def investigate(
    transaction_id: UUID,
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    row = db.execute(
        _case_query().where(Transaction.id == transaction_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Investigation not found.")

    tx, review, assessment = row
    source = db.get(Account, tx.source_account_id) if tx.source_account_id else None
    destination = db.get(Account, tx.destination_account_id)
    if destination is None:
        raise HTTPException(status_code=409, detail="Destination account is missing.")

    assessments = db.scalars(
        select(RiskAssessment)
        .where(RiskAssessment.transaction_id == tx.id)
        .order_by(RiskAssessment.created_at, RiskAssessment.id)
    ).all()
    entries = db.scalars(
        select(LedgerEntry)
        .where(LedgerEntry.transaction_id == tx.id)
        .order_by(LedgerEntry.created_at, LedgerEntry.id)
    ).all()

    predictions = []
    if source is not None:
        predictions.append(_prediction(db, tx, source, "source"))
    predictions.append(_prediction(db, tx, destination, "destination"))

    return InvestigationRead(
        **_summary(tx, review, assessment).model_dump(),
        source=_account_snapshot(db, source) if source else None,
        destination=_account_snapshot(db, destination),
        reviewer_id=review.reviewer_id if review else None,
        decision_notes=review.decision_notes if review and review.status != "pending" else None,
        assessments=[
            AssessmentRead(
                decision=item.decision.value,
                model_version=item.model_version,
                risk_score=item.risk_score,
                reason_code=item.reason_code,
                reason_message=item.reason_message,
                triggered_rules=_rules(item.triggered_rules_json),
                created_at=item.created_at,
            )
            for item in assessments
        ],
        entries=[
            EntryRead(
                account_id=entry.account_id,
                side=entry.side.value,
                amount_cents=entry.amount_cents,
                created_at=entry.created_at,
            )
            for entry in entries
        ],
        predictions=predictions,
    )


@router.post("/reviews/{review_id}/{decision}", response_model=DecisionRead)
def decide_review(
    review_id: UUID,
    decision: Literal["approve", "reject"],
    data: DecisionRequest,
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    try:
        review, tx = resolve_review(db, review_id, admin.id, decision, data.notes)
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return DecisionRead(
        transaction_id=tx.id,
        review_id=review.id,
        case_status=review.status,
        transaction_status=tx.status.value,
    )
