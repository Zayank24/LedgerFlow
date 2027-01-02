"""Read-only admin reporting for reconciliation, risk analytics and audits."""

import json
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from backend.auth import AuthenticatedUser, require_admin
from backend.core.enums import RiskDecision, TxStatus, TxType
from backend.models.accounts import Account, User
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import AuditLog, ReconciliationRun, Review, RiskAssessment
from backend.transactions import get_db_session


router = APIRouter(prefix="/admin/reporting", tags=["Reporting"])


# keep structured reports readable without exposing credential fields
def _safe_report(raw: str) -> dict[str, Any] | list[Any]:
    def redact(value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                normalized = key.lower().replace("-", "_")
                private = any(word in normalized for word in (
                    "password", "secret", "token", "authorization",
                    "credential", "cookie", "private_key", "api_key",
                ))
                result[key] = "[redacted]" if private else redact(item)
            return result
        if isinstance(value, list):
            return [redact(item) for item in value]
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, (dict, list)):
            return redact(parsed)
    except (ValueError, TypeError, RecursionError):
        pass
    return {"report_unavailable": True}


class BalanceRow(BaseModel):
    account_id: UUID
    email: str | None
    kind: str
    status: str
    currency: str
    ledger_cents: int
    cached_cents: int
    delta_cents: int


class CurrencySummary(BaseModel):
    currency: str
    accounts: int
    mismatched_accounts: int
    absolute_discrepancy_cents: int
    net_discrepancy_cents: int


class BalanceSnapshot(BaseModel):
    snapshot_at: datetime
    total_accounts: int
    mismatched_accounts: int
    currencies: list[CurrencySummary]
    items: list[BalanceRow]
    total: int


@router.get("/reconciliation/snapshot", response_model=BalanceSnapshot)
def reconciliation_snapshot(
    mismatches_only: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    # dashboard diagnostic only: compare the cache with posted ledger entries
    # include the clearing accounts, since their signed balances also matter
    posted = (
        select(
            LedgerEntry.account_id,
            func.sum(LedgerEntry.amount_cents).label("balance"),
        )
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(Transaction.status == TxStatus.POSTED)
        .group_by(LedgerEntry.account_id)
        .subquery()
    )
    ledger_balance = func.coalesce(posted.c.balance, 0)
    snapshot = (
        select(
            Account.id.label("account_id"),
            User.email.label("email"),
            Account.is_system_clearing.label("clearing"),
            Account.status.label("status"),
            Account.currency.label("currency"),
            ledger_balance.label("ledger_cents"),
            Account.cached_balance_cents.label("cached_cents"),
            (Account.cached_balance_cents - ledger_balance).label("delta_cents"),
        )
        .outerjoin(posted, posted.c.account_id == Account.id)
        .outerjoin(User, User.id == Account.owner_id)
        .where(Account.is_sandbox.is_(True))
        .subquery()
    )
    delta = snapshot.c.delta_cents
    grouped = db.execute(
        select(
            snapshot.c.currency,
            func.count(),
            func.sum(case((delta != 0, 1), else_=0)),
            func.coalesce(func.sum(func.abs(delta)), 0),
            func.coalesce(func.sum(delta), 0),
        )
        .group_by(snapshot.c.currency)
        .order_by(snapshot.c.currency)
    ).all()

    currencies = [
        CurrencySummary(
            currency=currency,
            accounts=int(count),
            mismatched_accounts=int(mismatches or 0),
            absolute_discrepancy_cents=int(absolute),
            net_discrepancy_cents=int(net),
        )
        for currency, count, mismatches, absolute, net in grouped
    ]
    total_accounts = sum(row.accounts for row in currencies)
    mismatched_accounts = sum(row.mismatched_accounts for row in currencies)

    stmt = select(snapshot)
    if mismatches_only:
        stmt = stmt.where(delta != 0)
    rows = db.execute(
        stmt.order_by(func.abs(delta).desc(), snapshot.c.account_id)
        .offset(offset)
        .limit(limit)
    ).mappings().all()

    return BalanceSnapshot(
        snapshot_at=datetime.now(timezone.utc),
        total_accounts=total_accounts,
        mismatched_accounts=mismatched_accounts,
        currencies=currencies,
        total=mismatched_accounts if mismatches_only else total_accounts,
        items=[
            BalanceRow(
                account_id=row["account_id"],
                email=row["email"],
                kind="clearing" if row["clearing"] else "customer",
                status=row["status"].value,
                currency=row["currency"],
                ledger_cents=int(row["ledger_cents"]),
                cached_cents=int(row["cached_cents"]),
                delta_cents=int(row["delta_cents"]),
            )
            for row in rows
        ],
    )


class RunRead(BaseModel):
    id: UUID
    status: str
    discrepancy_cents: int
    checked_accounts: int
    mismatched_accounts: int
    report: dict[str, Any] | list[Any]
    created_at: datetime


class RunList(BaseModel):
    items: list[RunRead]
    total: int


@router.get("/reconciliation/runs", response_model=RunList)
def reconciliation_runs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    # consume the persisted runs from the reconciliation engine
    total = db.scalar(select(func.count()).select_from(ReconciliationRun)) or 0
    rows = db.scalars(
        select(ReconciliationRun)
        .order_by(ReconciliationRun.created_at.desc(), ReconciliationRun.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return RunList(
        total=total,
        items=[
            RunRead(
                id=row.id,
                status=row.status,
                discrepancy_cents=row.discrepancy_cents,
                checked_accounts=row.checked_accounts,
                mismatched_accounts=row.mismatched_accounts,
                report=_safe_report(row.report_json),
                created_at=row.created_at,
            )
            for row in rows
        ],
    )


class AuditRead(BaseModel):
    id: UUID
    actor_user_id: UUID | None
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str
    metadata: dict[str, Any] | list[Any]
    created_at: datetime


class AuditList(BaseModel):
    items: list[AuditRead]
    total: int
    actions: list[str]
    entity_types: list[str]


@router.get("/audit-logs", response_model=AuditList)
def audit_logs(
    q: str = Query(default="", max_length=128),
    action: str = Query(default="", max_length=128),
    entity_type: str = Query(default="", max_length=64),
    from_date: date | None = None,
    to_date: date | None = None,
    sort: Literal["newest", "oldest"] = "newest",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="Start date must be before or equal to end date.")

    stmt = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_user_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if from_date:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(from_date, time.min, tzinfo=timezone.utc))
    if to_date:
        stmt = stmt.where(AuditLog.created_at <= datetime.combine(to_date, time.max, tzinfo=timezone.utc))
    if q.strip():
        search = q.strip().lower()
        conditions = [
            func.lower(column).contains(search, autoescape=True)
            for column in (
                AuditLog.action, AuditLog.entity_type, AuditLog.entity_id,
                User.email, cast(AuditLog.id, String), cast(AuditLog.actor_user_id, String),
            )
        ]
        try:
            identifier = UUID(search)
            conditions.extend([AuditLog.id == identifier, AuditLog.actor_user_id == identifier])
        except ValueError:
            pass
        stmt = stmt.where(or_(*conditions))

    filtered = stmt.with_only_columns(AuditLog.id, maintain_column_froms=True).subquery()
    total = db.scalar(select(func.count()).select_from(filtered)) or 0
    order = (
        (AuditLog.created_at.desc(), AuditLog.id.desc())
        if sort == "newest"
        else (AuditLog.created_at, AuditLog.id)
    )
    rows = db.execute(stmt.order_by(*order).offset(offset).limit(limit)).all()

    return AuditList(
        total=total,
        actions=list(db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)).all()),
        entity_types=list(db.scalars(select(AuditLog.entity_type).distinct().order_by(AuditLog.entity_type)).all()),
        items=[
            AuditRead(
                id=log.id,
                actor_user_id=log.actor_user_id,
                actor_email=email,
                action=log.action,
                entity_type=log.entity_type,
                entity_id=log.entity_id,
                metadata=_safe_report(log.metadata_json),
                created_at=log.created_at,
            )
            for log, email in rows
        ],
    )


class ClassMetric(BaseModel):
    label: str
    precision: float
    recall: float
    f1: float
    support: int


class ModelMetric(BaseModel):
    name: str
    macro_f1: float
    roc_auc: float
    log_loss: float
    accuracy: float
    test_samples: int
    classes: list[ClassMetric]
    confusion_matrix: list[list[int]]


class ModelEvaluation(BaseModel):
    selected_model: str
    artifact_present: bool
    dataset_rows: int
    train_rows: int
    test_rows: int
    class_order: list[str]
    label_provenance: str
    models: list[ModelMetric]


def _number(value: Any, *, probability: bool = False) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0 or (probability and number > 1):
        raise ValueError("Invalid metric")
    return number


def _count(value: Any) -> int:
    number = _number(value)
    if int(number) != number:
        raise ValueError("Invalid count")
    return int(number)


def _model_evaluation() -> ModelEvaluation | None:
    # use the same artifact location as the live inference helper
    default_model = Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "risk_model.joblib"
    model_path = Path(os.environ.get("LEDGERFLOW_ML_MODEL_PATH", str(default_model))).expanduser()
    try:
        with (model_path.parent / "model_metadata.json").open(encoding="utf-8") as file:
            metadata = json.load(file)
        labels = metadata["class_order"]
        if labels != ["allow", "pending_review", "reject"]:
            raise ValueError("Unexpected class order")
        models = []
        for name, metrics in metadata["metrics"].items():
            report = metrics["classification_report"]
            matrix = [[_count(value) for value in row] for row in metrics["confusion_matrix"]]
            if len(matrix) != len(labels) or any(len(row) != len(labels) for row in matrix):
                raise ValueError("Invalid confusion matrix")
            models.append(ModelMetric(
                name=name,
                macro_f1=_number(metrics["macro_f1"], probability=True),
                roc_auc=_number(metrics["roc_auc_ovr_macro"], probability=True),
                log_loss=_number(metrics["log_loss"]),
                accuracy=_number(report["accuracy"], probability=True),
                test_samples=_count(metrics["test_sample_count"]),
                classes=[
                    ClassMetric(
                        label=label,
                        precision=_number(report[label]["precision"], probability=True),
                        recall=_number(report[label]["recall"], probability=True),
                        f1=_number(report[label]["f1-score"], probability=True),
                        support=_count(report[label]["support"]),
                    )
                    for label in labels
                ],
                confusion_matrix=matrix,
            ))
        if metadata["model_name"] not in {model.name for model in models}:
            raise ValueError("Selected model missing")
        return ModelEvaluation(
            selected_model=metadata["model_name"],
            artifact_present=model_path.is_file(),
            dataset_rows=_count(metadata["dataset_row_count"]),
            train_rows=_count(metadata["split_row_counts"]["train"]),
            test_rows=_count(metadata["split_row_counts"]["test"]),
            class_order=labels,
            label_provenance="Synthetic, rule-derived outcomes; not confirmed real-world fraud or chargebacks.",
            models=models,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


class ReasonCount(BaseModel):
    reason: str
    count: int


class MetricsRead(BaseModel):
    window_days: int
    from_at: datetime
    to_at: datetime
    total_transactions: int
    transaction_counts: dict[str, int]
    flagged_transactions: int
    flagged_rate: float | None
    rejection_rate: float | None
    review_counts: dict[str, int]
    auto_rejected: int
    posted_volume_cents: dict[str, int]
    reasons: list[ReasonCount]
    model: ModelEvaluation | None


def _transaction_scope(start: datetime, end: datetime):
    source = aliased(Account)
    destination = aliased(Account)
    # measure customer deposits/transfers, not compensations or non-sandbox records
    return (
        select(
            Transaction.id,
            Transaction.status,
            Transaction.currency,
            Transaction.amount_cents,
        )
        .join(destination, destination.id == Transaction.destination_account_id)
        .outerjoin(source, source.id == Transaction.source_account_id)
        .where(
            Transaction.created_at >= start,
            Transaction.created_at <= end,
            destination.is_sandbox.is_(True),
            destination.is_system_clearing.is_(False),
            destination.owner_id.is_not(None),
            or_(
                and_(Transaction.tx_type == TxType.DEPOSIT, Transaction.source_account_id.is_(None)),
                and_(
                    Transaction.tx_type == TxType.TRANSFER,
                    source.is_sandbox.is_(True),
                    source.is_system_clearing.is_(False),
                    source.owner_id.is_not(None),
                ),
            ),
        )
        .subquery()
    )


@router.get("/metrics", response_model=MetricsRead)
def metrics(
    days: int = Query(default=30, ge=1, le=90),
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db_session),
):
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    scope = _transaction_scope(start, end)
    counts = {status.value: 0 for status in TxStatus}
    for status, count in db.execute(
        select(scope.c.status, func.count()).group_by(scope.c.status)
    ):
        counts[status.value] = int(count)
    total = sum(counts.values())

    # count each flagged transaction once, even after a later manual rejection
    original_flag = (
        select(RiskAssessment.id)
        .where(
            RiskAssessment.transaction_id == scope.c.id,
            RiskAssessment.decision.in_([RiskDecision.REVIEW, RiskDecision.REJECT]),
            RiskAssessment.model_version != "manual-review-v1",
        )
        .order_by(RiskAssessment.created_at, RiskAssessment.id)
        .limit(1)
        .correlate(scope)
        .scalar_subquery()
    )
    flag_counts = db.execute(
        select(RiskAssessment.reason_code, func.count())
        .select_from(scope)
        .join(RiskAssessment, RiskAssessment.id == original_flag)
        .group_by(RiskAssessment.reason_code)
        .order_by(func.count().desc(), RiskAssessment.reason_code)
    ).all()
    flagged = sum(int(count) for _, count in flag_counts)

    review_counts = {"pending": 0, "approved": 0, "rejected": 0}
    for status, count in db.execute(
        select(Review.status, func.count())
        .join(scope, scope.c.id == Review.transaction_id)
        .group_by(Review.status)
    ):
        review_counts[status] = int(count)

    auto_rejected = db.scalar(
        select(func.count())
        .select_from(scope)
        .outerjoin(Review, Review.transaction_id == scope.c.id)
        .where(scope.c.status == TxStatus.REJECTED, Review.id.is_(None))
    ) or 0

    volume = {
        currency: int(cents)
        for currency, cents in db.execute(
            select(scope.c.currency, func.sum(scope.c.amount_cents))
            .where(scope.c.status == TxStatus.POSTED)
            .group_by(scope.c.currency)
        )
    }
    return MetricsRead(
        window_days=days,
        from_at=start,
        to_at=end,
        total_transactions=total,
        transaction_counts=counts,
        flagged_transactions=flagged,
        flagged_rate=flagged / total if total else None,
        rejection_rate=counts["rejected"] / total if total else None,
        review_counts=review_counts,
        auto_rejected=int(auto_rejected),
        posted_volume_cents=volume,
        reasons=[ReasonCount(reason=reason or "unspecified", count=int(count)) for reason, count in flag_counts],
        model=_model_evaluation(),
    )
