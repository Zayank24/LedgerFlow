"""Pure comparison helpers for internal transactions and external settlements."""

import csv
from collections import defaultdict
from collections.abc import Mapping, MutableMapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


EXTERNAL_FIELDS = (
    "external_ref_id",
    "transaction_id",
    "amount_cents",
    "currency",
    "status",
    "settled_at",
)


def _value(record: object, field: str, *, fallback: str | None = None) -> Any:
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


def _amount(record: object) -> int:
    value = _value(record, "amount_cents")
    if isinstance(value, bool):
        raise ValueError("amount_cents must be an integer.")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("amount_cents must be an integer.") from exc


def _mismatch(
    mismatch_type: str,
    transaction_id: str,
    *,
    external: object | None = None,
    internal: object | None = None,
) -> dict[str, object]:
    expected_amount = _amount(internal) if internal is not None else None
    actual_amount = _amount(external) if external is not None else None
    expected_status = (
        _status(_value(internal, "status")) if internal is not None else None
    )
    actual_status = (
        _status(_value(external, "status")) if external is not None else None
    )
    return {
        "mismatch_type": mismatch_type,
        "transaction_id": transaction_id,
        "external_ref_id": (
            _value(external, "external_ref_id") if external is not None else None
        ),
        "expected_amount_cents": expected_amount,
        "actual_amount_cents": actual_amount,
        "diff_cents": (
            actual_amount - expected_amount
            if actual_amount is not None and expected_amount is not None
            else None
        ),
        "expected_status": expected_status,
        "actual_status": actual_status,
        "expected_currency": (
            _value(internal, "currency") if internal is not None else None
        ),
        "actual_currency": (
            _value(external, "currency") if external is not None else None
        ),
        "status": "open",
    }


def reconcile_records(
    internal_txs: Sequence[object],
    external_records: Sequence[object],
) -> dict[str, object]:
    """Compare transaction groups; ``diff_cents`` is external minus internal.

    A duplicate settlement produces one mismatch per duplicated transaction ID.
    """
    internal_by_id: dict[str, object] = {}
    for transaction in internal_txs:
        transaction_id = str(
            _value(transaction, "transaction_id", fallback="id")
        )
        if transaction_id in internal_by_id:
            raise ValueError(f"Duplicate internal transaction_id '{transaction_id}'.")
        internal_by_id[transaction_id] = transaction

    external_by_id: dict[str, list[object]] = defaultdict(list)
    for record in external_records:
        transaction_id = str(_value(record, "transaction_id"))
        external_by_id[transaction_id].append(record)

    mismatches: list[dict[str, object]] = []
    matched_count = 0

    for transaction_id, internal in internal_by_id.items():
        external_group = external_by_id.get(transaction_id, [])
        if not external_group:
            mismatches.append(
                _mismatch("missing_external", transaction_id, internal=internal)
            )
            continue

        if len(external_group) > 1:
            mismatches.append(
                _mismatch(
                    "duplicate_settlement",
                    transaction_id,
                    external=external_group[1],
                    internal=internal,
                )
            )
            continue

        external = external_group[0]
        expected_amount = _amount(internal)
        actual_amount = _amount(external)
        expected_currency = _value(internal, "currency")
        actual_currency = _value(external, "currency")
        expected_status = _status(_value(internal, "status"))
        actual_status = _status(_value(external, "status"))

        if expected_amount != actual_amount:
            mismatch_type = "amount_mismatch"
        elif expected_currency != actual_currency:
            mismatch_type = "currency_mismatch"
        elif expected_status != actual_status:
            mismatch_type = "status_mismatch"
        else:
            matched_count += 1
            continue

        mismatches.append(
            _mismatch(
                mismatch_type,
                transaction_id,
                external=external,
                internal=internal,
            )
        )

    for transaction_id, external_group in external_by_id.items():
        if transaction_id not in internal_by_id:
            if len(external_group) > 1:
                mismatches.append(
                    _mismatch(
                        "duplicate_settlement",
                        transaction_id,
                        external=external_group[1],
                    )
                )
            else:
                mismatches.append(
                    _mismatch(
                        "missing_internal",
                        transaction_id,
                        external=external_group[0],
                    )
                )

    total_internal_cents = sum(_amount(tx) for tx in internal_by_id.values())
    total_external_cents = sum(
        _amount(record) for record in external_records
    )
    return {
        "matched_count": matched_count,
        "mismatch_count": len(mismatches),
        "total_internal_cents": total_internal_cents,
        "total_external_cents": total_external_cents,
        "net_diff_cents": total_external_cents - total_internal_cents,
        "mismatches": mismatches,
    }


def load_external_feed(path: str | Path) -> list[dict[str, str | int]]:
    """Read and validate the settlement CSV, converting ``amount_cents`` to int."""
    with Path(path).open(encoding="utf-8-sig", newline="") as feed_file:
        reader = csv.DictReader(feed_file)
        if reader.fieldnames is None:
            raise ValueError("External settlement CSV is missing its header.")
        missing_fields = set(EXTERNAL_FIELDS) - set(reader.fieldnames)
        if missing_fields:
            missing = ", ".join(sorted(missing_fields))
            raise ValueError(f"External settlement CSV is missing fields: {missing}.")

        records: list[dict[str, str | int]] = []
        for row_number, row in enumerate(reader, start=2):
            try:
                amount = int(row["amount_cents"])
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid amount_cents on CSV row {row_number}."
                ) from exc
            normalized = {field: row[field] for field in EXTERNAL_FIELDS}
            normalized["amount_cents"] = amount
            records.append(normalized)
    return records


def create_compensating_entry(
    mismatch: MutableMapping[str, object],
    actor: str,
    reason: str,
    existing_entries: list[dict[str, object]] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Create an in-memory adjustment for an amount mismatch and audit it.

    The adjustment is the external-minus-internal difference. The function
    appends it to ``existing_entries`` when supplied and marks ``mismatch``
    resolved; callers remain responsible for durable ledger and audit writes.
    """
    transaction_id = str(mismatch.get("transaction_id", ""))
    mismatch_type = str(mismatch.get("mismatch_type", ""))
    idempotency_key = f"comp:{transaction_id}:{mismatch_type}"

    if existing_entries is not None:
        for entry in existing_entries:
            if entry.get("idempotency_key") == idempotency_key:
                mismatch["status"] = "resolved"
                mismatch["compensating_entry_id"] = entry["id"]
                return entry

    if mismatch.get("status") == "resolved":
        raise ValueError("Mismatch has already been resolved.")
    if mismatch.get("status") != "open":
        raise ValueError("Only open mismatches can be compensated.")
    if mismatch_type == "currency_mismatch":
        raise ValueError("Currency mismatches require manual review.")
    if mismatch_type != "amount_mismatch":
        raise ValueError(
            f"Automatic compensation is not supported for '{mismatch_type}'."
        )
    if not transaction_id:
        raise ValueError("Mismatch is missing transaction_id.")

    amount_cents = mismatch.get("diff_cents")
    if (
        isinstance(amount_cents, bool)
        or not isinstance(amount_cents, int)
        or amount_cents == 0
    ):
        raise ValueError("Amount mismatch must have a non-zero integer diff_cents.")

    expected_currency = mismatch.get("expected_currency")
    actual_currency = mismatch.get("actual_currency")
    if not expected_currency or expected_currency != actual_currency:
        raise ValueError("Compensation requires matching, known currencies.")
    if not actor.strip():
        raise ValueError("actor must not be empty.")
    if not reason.strip():
        raise ValueError("reason must not be empty.")

    created_at = now or datetime.now(timezone.utc)
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError("Compensating entry time must be timezone-aware.")

    entry_id = str(uuid4())
    entry: dict[str, object] = {
        "id": entry_id,
        "entry_type": "compensating",
        "reference_transaction_id": transaction_id,
        "amount_cents": amount_cents,
        "currency": expected_currency,
        "reason": reason,
        "actor": actor,
        "created_at": created_at,
        "idempotency_key": idempotency_key,
    }
    entry["audit_event"] = {
        "action": "reconciliation.compensating_entry_created",
        "transaction_id": transaction_id,
        "mismatch_type": mismatch_type,
        "actor": actor,
        "amount_cents": amount_cents,
        "reason": reason,
        "created_at": created_at,
    }

    if existing_entries is not None:
        existing_entries.append(entry)
    mismatch["status"] = "resolved"
    mismatch["compensating_entry_id"] = entry_id
    return entry
