"""Reconciliation and sandbox API routes.

Run history, mismatches, and compensating entries are process-local and are
lost on restart; durable storage will be added with a later persistence step.
"""

import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.db import create_session
from backend.models.ledger import Transaction
from backend.services.reconciliation_service import (
    create_compensating_entry,
    load_external_feed,
    reconcile_records,
)
from backend.services.sandbox_service import SCENARIOS, list_scenarios, run_scenario


router = APIRouter(tags=["Reconciliation"])
_STORE_LOCK = threading.RLock()
_RUNS: list[dict[str, Any]] = []
_MISMATCHES: dict[str, dict[str, Any]] = {}
_COMPENSATING_ENTRIES: list[dict[str, Any]] = []
_DEFAULT_FEED_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "external_settlements.csv"
)


class ReconciliationRequest(BaseModel):
    internal_txs: list[dict[str, Any]] | None = None
    external_records: list[dict[str, Any]] | None = None


class CompensationRequest(BaseModel):
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)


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
        else load_external_feed(_DEFAULT_FEED_PATH)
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
        else load_external_feed(_DEFAULT_FEED_PATH)
    )
    if payload is None or payload.internal_txs is None:
        baseline_internal, baseline_external = _clean_sandbox_baseline(
            external_records
        )
        return baseline_internal, baseline_external
    return payload.internal_txs, external_records


@router.post("/reconciliation/run")
def run_reconciliation(payload: ReconciliationRequest | None = None) -> dict[str, Any]:
    try:
        internal_txs, external_records = _request_records(payload)
        reconciliation = reconcile_records(internal_txs, external_records)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    run_id = str(uuid4())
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

    return {**run, "mismatches": mismatches}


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
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[dict[str, Any]]:
    with _STORE_LOCK:
        mismatches = list(_MISMATCHES.values())
        if status is not None:
            mismatches = [item for item in mismatches if item["status"] == status]
        if mismatch_type is not None:
            mismatches = [
                item
                for item in mismatches
                if item["mismatch_type"] == mismatch_type
            ]
        return [dict(item) for item in mismatches[:limit]]


@router.post("/reconciliation/mismatches/{mismatch_id}/compensate")
def compensate_mismatch(
    mismatch_id: str,
    payload: CompensationRequest,
) -> dict[str, Any]:
    with _STORE_LOCK:
        mismatch = _MISMATCHES.get(mismatch_id)
        if mismatch is None:
            raise HTTPException(status_code=404, detail="Mismatch not found.")
        if mismatch["status"] == "resolved":
            raise HTTPException(status_code=409, detail="Mismatch is already resolved.")

        try:
            entry = create_compensating_entry(
                mismatch,
                actor=payload.actor,
                reason=payload.reason,
                existing_entries=_COMPENSATING_ENTRIES,
            )
        except ValueError as exc:
            status_code = 409 if "already been resolved" in str(exc) else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    return {
        "compensating_entry": entry,
        "mismatch": mismatch,
        "audit_event": entry["audit_event"],
    }


@router.get("/sandbox/scenarios")
def get_sandbox_scenarios() -> list[dict[str, str]]:
    return list_scenarios()


@router.post("/sandbox/scenarios/{name}")
def execute_sandbox_scenario(
    name: str,
    payload: ReconciliationRequest | None = None,
) -> dict[str, object]:
    if name not in SCENARIOS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown reconciliation scenario '{name}'.",
        )
    try:
        internal_txs, external_records = _sandbox_records(payload)
        return run_scenario(
            name,
            internal_txs,
            external_records,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
