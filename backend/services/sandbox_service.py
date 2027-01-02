"""Repeatable sandbox scenarios for exercising reconciliation mismatches."""

from copy import deepcopy
from collections.abc import Mapping, MutableMapping, Sequence
from datetime import datetime, timezone
from typing import Any

from backend.services.reconciliation_service import reconcile_records


AMOUNT_TAMPER_OFFSET_CENTS = 100

SCENARIOS: dict[str, dict[str, str]] = {
    "duplicate_webhook": {
        "name": "duplicate_webhook",
        "description": "Duplicates one settled external record.",
        "expected_mismatch_type": "duplicate_settlement",
    },
    "amount_tamper": {
        "name": "amount_tamper",
        "description": "Increases one settled external amount by 100 cents.",
        "expected_mismatch_type": "amount_mismatch",
    },
    "status_drift": {
        "name": "status_drift",
        "description": "Changes one settled external status.",
        "expected_mismatch_type": "status_mismatch",
    },
    "timeout_before_settlement": {
        "name": "timeout_before_settlement",
        "description": "Removes one settlement from the external feed.",
        "expected_mismatch_type": "missing_external",
    },
    "missing_internal_record": {
        "name": "missing_internal_record",
        "description": "Adds an external settlement with no internal transaction.",
        "expected_mismatch_type": "missing_internal",
    },
    "currency_drift": {
        "name": "currency_drift",
        "description": "Changes the currency on one settled external record.",
        "expected_mismatch_type": "currency_mismatch",
    },
}


def list_scenarios() -> list[dict[str, str]]:
    """Return scenario metadata without exposing the mutable registry."""
    return [deepcopy(scenario) for scenario in SCENARIOS.values()]


def _record_value(record: object, field: str, *, fallback: str | None = None) -> Any:
    if isinstance(record, Mapping):
        if field in record:
            return record[field]
        if fallback is not None and fallback in record:
            return record[fallback]
    else:
        if hasattr(record, field):
            return getattr(record, field)
        if fallback is not None and hasattr(record, fallback):
            return getattr(record, fallback)
    raise ValueError(f"Record is missing required field '{field}'.")


def _status(value: object) -> str:
    return str(getattr(value, "value", value))


def _find_clean_record(
    internal_txs: Sequence[object],
    external_records: Sequence[MutableMapping[str, object]],
) -> tuple[int, MutableMapping[str, object]]:
    internal_by_id = {
        str(_record_value(transaction, "transaction_id", fallback="id")): transaction
        for transaction in internal_txs
    }
    external_groups: dict[str, list[MutableMapping[str, object]]] = {}
    for record in external_records:
        transaction_id = str(_record_value(record, "transaction_id"))
        external_groups.setdefault(transaction_id, []).append(record)

    for index, record in enumerate(external_records):
        transaction_id = str(_record_value(record, "transaction_id"))
        internal = internal_by_id.get(transaction_id)
        if internal is None or len(external_groups[transaction_id]) != 1:
            continue
        if (
            int(_record_value(internal, "amount_cents"))
            == int(_record_value(record, "amount_cents"))
            and _record_value(internal, "currency")
            == _record_value(record, "currency")
            and _status(_record_value(internal, "status"))
            == _status(_record_value(record, "status"))
        ):
            return index, record

    raise ValueError(
        "Scenario requires at least one exactly matched internal/external record."
    )


def _new_external_transaction_id(
    internal_txs: Sequence[object],
    external_records: Sequence[MutableMapping[str, object]],
) -> str:
    used_ids = {
        str(_record_value(tx, "transaction_id", fallback="id"))
        for tx in internal_txs
    }
    used_ids.update(
        str(_record_value(record, "transaction_id"))
        for record in external_records
    )
    base_id = "sandbox-only-transaction"
    transaction_id = base_id
    suffix = 1
    while transaction_id in used_ids:
        transaction_id = f"{base_id}-{suffix}"
        suffix += 1
    return transaction_id


def run_scenario(
    name: str,
    internal_txs: Sequence[object],
    external_records: Sequence[object],
    actor: str = "sandbox",
) -> dict[str, object]:
    """Run one named discrepancy scenario without mutating caller-owned data."""
    if name not in SCENARIOS:
        raise ValueError(f"Unknown reconciliation scenario '{name}'.")

    internal_copy = deepcopy(list(internal_txs))
    external_copy = deepcopy(list(external_records))
    if any(not isinstance(record, MutableMapping) for record in external_copy):
        raise ValueError("External settlement records must be mutable mappings.")

    scenario = deepcopy(SCENARIOS[name])
    target_index, target = _find_clean_record(internal_copy, external_copy)

    if name == "duplicate_webhook":
        external_copy.append(deepcopy(target))
    elif name == "amount_tamper":
        target["amount_cents"] = (
            int(_record_value(target, "amount_cents"))
            + AMOUNT_TAMPER_OFFSET_CENTS
        )
    elif name == "status_drift":
        current_status = _status(_record_value(target, "status"))
        target["status"] = "failed" if current_status != "failed" else "posted"
    elif name == "timeout_before_settlement":
        external_copy.pop(target_index)
    elif name == "missing_internal_record":
        external_only = deepcopy(target)
        external_only["transaction_id"] = _new_external_transaction_id(
            internal_copy, external_copy
        )
        external_only["external_ref_id"] = "sandbox-only-settlement"
        used_refs = {
            str(_record_value(record, "external_ref_id"))
            for record in external_copy
        }
        suffix = 1
        while external_only["external_ref_id"] in used_refs:
            external_only["external_ref_id"] = f"sandbox-only-settlement-{suffix}"
            suffix += 1
        external_copy.append(external_only)
    elif name == "currency_drift":
        currency = str(_record_value(target, "currency"))
        target["currency"] = "USD" if currency != "USD" else "CAD"

    reconciliation = reconcile_records(internal_copy, external_copy)
    audit_event = {
        "action": "sandbox.scenario_executed",
        "scenario_name": name,
        "actor": actor,
        "mismatch_count": reconciliation["mismatch_count"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return {
        "scenario": scenario,
        "reconciliation": reconciliation,
        "audit_event": audit_event,
    }
