"""Reconciliation and sandbox API routes.

Run history, mismatches, and compensating entries are process-local and are
lost on restart; durable storage will be added with a later persistence step.
"""

import threading
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.auth import AuthenticatedUser, require_admin
from backend.db import create_session
from backend.models.ledger import Transaction
from backend.services.reconciliation_service import (
    create_compensating_entry,
    load_external_feed,
    reconcile_records,
)
from backend.services.sandbox_service import SCENARIOS, list_scenarios, run_scenario


router = APIRouter(tags=["Reconciliation"], dependencies=[Depends(require_admin)])
_STORE_LOCK = threading.RLock()
_RUNS: list[dict[str, Any]] = []
_MISMATCHES: dict[str, dict[str, Any]] = {}
_COMPENSATING_ENTRIES: list[dict[str, Any]] = []
_SESSION_AUDITS: list[dict[str, Any]] = []
_DEFAULT_FEED_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "external_settlements.csv"
)


class ReconciliationRequest(BaseModel):
    internal_txs: list[dict[str, Any]] | None = None
    external_records: list[dict[str, Any]] | None = None


class CompensationRequest(BaseModel):
    # Accept the old client field, but never trust a supplied actor identity.
    actor: str | None = None
    reason: str = Field(min_length=1, max_length=500)


def _audit(admin: AuthenticatedUser, action: str, entity_type: str,
           entity_id: str, metadata: dict[str, Any]) -> None:
    # Called under the store lock; audits have the same lifetime as engine runs.
    _SESSION_AUDITS.append({
        "id": str(uuid4()),
        "actor_user_id": str(admin.id),
        "actor_email": str(admin.email),
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "metadata": deepcopy(metadata),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })


def _demo_records(run_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # Fresh synthetic IDs avoid deduplicating adjustments across unrelated demos.
    def internal(suffix: str, amount: int) -> dict[str, Any]:
        return {
            "transaction_id": f"demo-{run_id}-{suffix}",
            "amount_cents": amount, "currency": "CAD", "status": "posted",
        }

    rows = [internal("matched", 5000), internal("amount", 1200), internal("missing", 800)]
    external = [
        {**rows[0], "external_ref_id": f"demo-{run_id}-ext-1"},
        {**rows[1], "amount_cents": 1300, "external_ref_id": f"demo-{run_id}-ext-2"},
    ]
    return rows, external


def _feed() -> list[dict[str, Any]]:
    try:
        return load_external_feed(_DEFAULT_FEED_PATH)
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail="External settlement CSV is unavailable. Run the feed generator from the repository root.",
        ) from exc


def _default_internal_transactions() -> list[Transaction]:
    with create_session() as session:
        return list(session.scalars(select(Transaction)).all())


def _request_records(
    payload: ReconciliationRequest | None,
) -> tuple[list[object], list[dict[str, str | int]]]:
    internal_txs = (
        payload.internal_txs
        if payload is not None and payload.internal_txs is not None
        else _default_internal_transactions()
    )
    external_records = (
        payload.external_records
        if payload is not None and payload.external_records is not None
        else _feed()
    )
    return internal_txs, external_records


def _clean_sandbox_baseline(
    external_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Create a clean paired baseline from one external record per transaction."""
    unique_external: list[dict[str, Any]] = []
    seen_transaction_ids: set[str] = set()
    for record in external_records:
        transaction_id = str(record["transaction_id"])
        if transaction_id in seen_transaction_ids:
            continue
        seen_transaction_ids.add(transaction_id)
        unique_external.append(record)

    internal = [
        {
            "transaction_id": str(record["transaction_id"]),
            "amount_cents": int(record["amount_cents"]),
            "currency": record["currency"],
            "status": record["status"],
        }
        for record in unique_external
    ]
    return internal, unique_external


def _sandbox_records(
    payload: ReconciliationRequest | None,
) -> tuple[list[object], list[dict[str, Any]]]:
    external_records = (
        payload.external_records
        if payload is not None and payload.external_records is not None
        else _feed()
    )
    if payload is None or payload.internal_txs is None:
        baseline_internal, baseline_external = _clean_sandbox_baseline(
            external_records
        )
        return baseline_internal, baseline_external
    return payload.internal_txs, external_records


@router.post("/reconciliation/run")
def run_reconciliation(
    payload: ReconciliationRequest | None = None,
    mode: Literal["database", "demo"] = "database",
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    run_id = str(uuid4())
    source = "custom" if payload and (
        payload.internal_txs is not None or payload.external_records is not None
    ) else mode
    try:
        if mode == "demo":
            if source == "custom":
                raise ValueError("Demo mode does not accept custom records.")
            internal_txs, external_records = _demo_records(run_id)
        else:
            internal_txs, external_records = _request_records(payload)
        reconciliation = reconcile_records(internal_txs, external_records)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    created_at = datetime.now(timezone.utc).isoformat()
    mismatches: list[dict[str, Any]] = []
    for result in reconciliation["mismatches"]:
        mismatch = {
            **result,
            "mismatch_id": str(uuid4()),
            "run_id": run_id,
        }
        mismatches.append(mismatch)

    run = {
        "run_id": run_id,
        "source": source,
        "created_at": created_at,
        "matched_count": reconciliation["matched_count"],
        "mismatch_count": reconciliation["mismatch_count"],
        "total_internal_cents": reconciliation["total_internal_cents"],
        "total_external_cents": reconciliation["total_external_cents"],
        "net_diff_cents": reconciliation["net_diff_cents"],
    }
    with _STORE_LOCK:
        _RUNS.insert(0, run)
        for mismatch in mismatches:
            _MISMATCHES[mismatch["mismatch_id"]] = mismatch
        _audit(admin, "reconciliation.run_completed", "reconciliation_run", run_id, {
            "source": source,
            "matched_count": run["matched_count"],
            "mismatch_count": run["mismatch_count"],
            "net_diff_cents": run["net_diff_cents"],
        })
        return deepcopy({**run, "mismatches": mismatches})


@router.get("/reconciliation/runs")
def list_reconciliation_runs(
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, Any]]:
    with _STORE_LOCK:
        return [dict(run) for run in _RUNS[:limit]]


@router.get("/reconciliation/mismatches")
def list_reconciliation_mismatches(
    status: str | None = None,
    mismatch_type: str | None = None,
    run_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    with _STORE_LOCK:
        mismatches = list(_MISMATCHES.values())
        if run_id is not None:
            mismatches = [item for item in mismatches if item["run_id"] == run_id]
        if status is not None:
            mismatches = [item for item in mismatches if item["status"] == status]
        if mismatch_type is not None:
            mismatches = [
                item
                for item in mismatches
                if item["mismatch_type"] == mismatch_type
            ]
        return deepcopy(mismatches[offset:offset + limit])


@router.post("/reconciliation/mismatches/{mismatch_id}/compensate")
def compensate_mismatch(
    mismatch_id: str,
    payload: CompensationRequest,
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    with _STORE_LOCK:
        mismatch = _MISMATCHES.get(mismatch_id)
        if mismatch is None:
            raise HTTPException(status_code=404, detail="Mismatch not found.")
        if mismatch["status"] == "resolved":
            raise HTTPException(status_code=409, detail="Mismatch is already resolved.")

        # Do not reuse a previous adjustment if the external amount has changed.
        key = f"comp:{mismatch['transaction_id']}:{mismatch['mismatch_type']}"
        reason = payload.reason.strip()
        if not reason:
            raise HTTPException(status_code=400, detail="Enter a compensation reason.")
        if (
            mismatch["mismatch_type"] == "amount_mismatch"
            and mismatch["expected_currency"] != mismatch["actual_currency"]
        ):
            raise HTTPException(status_code=400, detail="Compensation requires matching currencies.")
        for previous in _COMPENSATING_ENTRIES:
            if previous["idempotency_key"] == key and (
                previous["amount_cents"] != mismatch["diff_cents"]
                or previous["currency"] != mismatch["expected_currency"]
            ):
                raise HTTPException(status_code=409, detail="A different adjustment already exists. Manual review required.")
        before = len(_COMPENSATING_ENTRIES)
        try:
            entry = create_compensating_entry(
                mismatch,
                actor=str(admin.email),
                reason=reason,
                existing_entries=_COMPENSATING_ENTRIES,
            )
        except ValueError as exc:
            status_code = 409 if "already been resolved" in str(exc) else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

        # Log a newly created adjustment once; log a distinct reuse separately.
        created = len(_COMPENSATING_ENTRIES) > before
        _audit(
            admin,
            "reconciliation.compensating_entry_created" if created
            else "reconciliation.compensating_entry_reused",
            "reconciliation_mismatch",
            mismatch_id,
            {
                "run_id": mismatch["run_id"],
                "transaction_id": mismatch["transaction_id"],
                "entry_id": entry["id"],
                "amount_cents": entry["amount_cents"],
                "currency": entry["currency"],
                "reason": reason,
            },
        )
        return deepcopy({
            "compensating_entry": entry,
            "mismatch": mismatch,
            "audit_event": entry["audit_event"],
            "created": created,
        })


@router.get("/sandbox/scenarios")
def get_sandbox_scenarios() -> list[dict[str, str]]:
    return list_scenarios()


@router.post("/sandbox/scenarios/{name}")
def execute_sandbox_scenario(
    name: str,
    payload: ReconciliationRequest | None = None,
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, object]:
    if name not in SCENARIOS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown reconciliation scenario '{name}'.",
        )
    try:
        internal_txs, external_records = _sandbox_records(payload)
        result = run_scenario(
            name,
            internal_txs,
            external_records,
            actor=str(admin.email),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with _STORE_LOCK:
        _audit(admin, "sandbox.scenario_executed", "sandbox_scenario", name, {
            "mismatch_count": result["reconciliation"]["mismatch_count"],
            "expected_mismatch_type": result["scenario"]["expected_mismatch_type"],
        })
    return result


@router.get("/reconciliation/audit-events")
def list_session_audits(
    q: str = Query(default="", max_length=128),
    action: str = "",
    entity_type: str = "",
    from_date: date | None = None,
    to_date: date | None = None,
    sort: Literal["newest", "oldest"] = "newest",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="Start date must not be after end date.")
    needle = q.strip().casefold()
    with _STORE_LOCK:
        rows = deepcopy(_SESSION_AUDITS)
    actions = sorted({row["action"] for row in rows})
    entities = sorted({row["entity_type"] for row in rows})

    def matches(row: dict[str, Any]) -> bool:
        event_date = datetime.fromisoformat(row["created_at"]).date()
        searchable = [row["id"], row["actor_user_id"], row["actor_email"],
                      row["action"], row["entity_type"], row["entity_id"],
                      str(row["metadata"])]
        return (
            (not needle or any(needle in str(field).casefold() for field in searchable))
            and (not action or row["action"] == action)
            and (not entity_type or row["entity_type"] == entity_type)
            and (from_date is None or event_date >= from_date)
            and (to_date is None or event_date <= to_date)
        )

    filtered = sorted(
        (row for row in rows if matches(row)),
        key=lambda row: row["created_at"], reverse=sort == "newest",
    )
    return {
        "items": filtered[offset:offset + limit],
        "total": len(filtered), "actions": actions, "entity_types": entities,
    }
