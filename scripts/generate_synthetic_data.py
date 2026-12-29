"""Generate deterministic, risk-labeled LedgerFlow transaction examples.

Run from the repository root with:
    python -m scripts.generate_synthetic_data --rows 1000 --format both

The CSV and JSONL files are written under ``ml/`` by default. Activity counts
and rolling volume describe prior activity: volume includes posted activity in
the preceding 24 hours, while the burst and velocity counts include all prior
attempts in their configured windows. The current transaction is added when
checking count thresholds. Labels use backend risk-policy precedence, so a
status or cap rejection takes priority over a velocity or high-value review.
Each row includes its scenario tag and reason code to make generated labels
auditable.
"""

import argparse
import csv
from dataclasses import dataclass
import json
import random
from pathlib import Path
from typing import Sequence

from backend.core.enums import AccountStatus, TxType
from backend.core.risk_config import RiskSettings


SEED = 42
FIELDS = (
    "tx_type",
    "amount_cents",
    "currency",
    "account_status",
    "rolling_24h_volume_cents",
    "recent_tx_count_burst",
    "recent_tx_count_velocity",
    "burst_window_seconds",
    "velocity_window_seconds",
    "high_value",
    "label",
    "reason_code",
    "scenario_tag",
)


@dataclass(frozen=True)
class Scenario:
    tag: str
    tx_type: TxType
    account_status: AccountStatus
    amount_min: int
    amount_max: int
    volume_min: int = 0
    volume_max: int = 0
    burst_count: int = 0
    velocity_count: int = 0


def _scenarios(settings: RiskSettings) -> list[Scenario]:
    """Create balanced scenarios using the same policy thresholds as the API."""
    verified = settings.verified
    unverified = settings.unverified
    under_review = settings.under_review
    frozen = settings.frozen

    scenarios = [
        Scenario(
            "normal-verified-deposit",
            TxType.DEPOSIT,
            AccountStatus.VERIFIED,
            5_000,
            300_000,
            volume_max=250_000,
        ),
        Scenario(
            "normal-verified-transfer",
            TxType.TRANSFER,
            AccountStatus.VERIFIED,
            5_000,
            250_000,
            volume_max=250_000,
        ),
        Scenario(
            "normal-unverified-deposit",
            TxType.DEPOSIT,
            AccountStatus.UNVERIFIED,
            1_000,
            min(50_000, unverified.max_deposit_cents or 50_000),
            volume_max=50_000,
        ),
        Scenario(
            "velocity-burst-review",
            TxType.TRANSFER,
            AccountStatus.VERIFIED,
            10_000,
            50_000,
            volume_max=100_000,
            burst_count=settings.velocity_burst_max_tx_count,
            velocity_count=min(4, settings.velocity_max_tx_count - 1),
        ),
        Scenario(
            "velocity-window-review",
            TxType.TRANSFER,
            AccountStatus.VERIFIED,
            10_000,
            50_000,
            volume_max=100_000,
            burst_count=min(2, settings.velocity_burst_max_tx_count - 1),
            velocity_count=settings.velocity_max_tx_count,
        ),
        Scenario(
            "high-value-review",
            TxType.DEPOSIT,
            AccountStatus.VERIFIED,
            max(1, settings.high_value_review_threshold_cents),
            max(1, settings.high_value_review_threshold_cents),
        ),
        Scenario(
            "unverified-transfer-restricted",
            TxType.TRANSFER,
            AccountStatus.UNVERIFIED,
            5_000,
            20_000,
        ),
        Scenario(
            "under-review-withdrawal-restricted",
            TxType.WITHDRAWAL,
            AccountStatus.UNDER_REVIEW,
            5_000,
            20_000,
        ),
        Scenario(
            "frozen-deposit-restricted",
            TxType.DEPOSIT,
            AccountStatus.FROZEN,
            1_000,
            10_000,
        ),
    ]

    if verified.max_transfer_cents is not None:
        cap = verified.max_transfer_cents
        scenarios.append(
            Scenario(
                "verified-transfer-cap-breach",
                TxType.TRANSFER,
                AccountStatus.VERIFIED,
                cap + 1,
                cap + 1,
            )
        )

    if verified.daily_volume_cap_cents is not None:
        amount = max(
            1,
            min(
                50_000,
                verified.max_deposit_cents or 50_000,
                verified.daily_volume_cap_cents,
            ),
        )
        scenarios.append(
            Scenario(
                "verified-deposit-daily-cap-breach",
                TxType.DEPOSIT,
                AccountStatus.VERIFIED,
                amount,
                amount,
                volume_min=max(0, verified.daily_volume_cap_cents - amount + 1),
                volume_max=max(0, verified.daily_volume_cap_cents - amount + 1),
            )
        )

    if under_review.max_transfer_cents is not None:
        cap = under_review.max_transfer_cents
        scenarios.append(
            Scenario(
                "under-review-transfer-cap-breach",
                TxType.TRANSFER,
                AccountStatus.UNDER_REVIEW,
                cap + 1,
                cap + 1,
            )
        )

    if unverified.max_deposit_cents is not None:
        cap = unverified.max_deposit_cents
        scenarios.append(
            Scenario(
                "unverified-deposit-cap-breach",
                TxType.DEPOSIT,
                AccountStatus.UNVERIFIED,
                cap + 1,
                cap + 1,
            )
        )

    return scenarios


def _policy_fields(tx_type: TxType) -> tuple[str, str]:
    if tx_type == TxType.DEPOSIT:
        return "allow_deposit", "max_deposit_cents"
    if tx_type == TxType.TRANSFER:
        return "allow_transfer", "max_transfer_cents"
    return "allow_withdraw", "max_withdraw_cents"


def _classify(row: dict[str, object], settings: RiskSettings) -> tuple[str, str]:
    """Apply the backend's hard-rejection precedence and review rules."""
    tx_type = TxType(str(row["tx_type"]))
    policy = settings.policy_for(str(row["account_status"]))
    allowed_field, cap_field = _policy_fields(tx_type)
    amount = int(row["amount_cents"])

    if not getattr(policy, allowed_field):
        return "reject", "account_status_disallowed"

    transaction_cap = getattr(policy, cap_field)
    if transaction_cap is not None and amount > transaction_cap:
        return "reject", "transaction_cap_exceeded"

    volume_cap = policy.daily_volume_cap_cents
    if (
        volume_cap is not None
        and int(row["rolling_24h_volume_cents"]) + amount > volume_cap
    ):
        return "reject", "daily_volume_cap_exceeded"

    if int(row["recent_tx_count_burst"]) + 1 > settings.velocity_burst_max_tx_count:
        return "pending_review", "velocity_burst_exceeded"
    if int(row["recent_tx_count_velocity"]) + 1 > settings.velocity_max_tx_count:
        return "pending_review", "velocity_window_exceeded"
    if amount >= settings.high_value_review_threshold_cents:
        return "pending_review", "high_value_review"
    return "allow", "approved"


def generate_rows(
    row_count: int,
    *,
    settings: RiskSettings | None = None,
) -> list[dict[str, object]]:
    """Generate exactly ``row_count`` reproducible examples with balanced tags."""
    if row_count < 1:
        raise ValueError("row_count must be at least 1")

    active_settings = settings or RiskSettings()
    rng = random.Random(SEED)
    scenarios = _scenarios(active_settings)
    rng.shuffle(scenarios)
    rows: list[dict[str, object]] = []

    for index in range(row_count):
        scenario = scenarios[index % len(scenarios)]
        amount = rng.randint(scenario.amount_min, scenario.amount_max)
        volume = rng.randint(scenario.volume_min, scenario.volume_max)
        row: dict[str, object] = {
            "tx_type": scenario.tx_type.value,
            "amount_cents": amount,
            "currency": rng.choice(("CAD", "USD", "EUR")),
            "account_status": scenario.account_status.value,
            "rolling_24h_volume_cents": volume,
            "recent_tx_count_burst": scenario.burst_count,
            "recent_tx_count_velocity": scenario.velocity_count,
            "burst_window_seconds": active_settings.velocity_burst_window_seconds,
            "velocity_window_seconds": active_settings.velocity_window_seconds,
            "high_value": amount >= active_settings.high_value_review_threshold_cents,
            "scenario_tag": scenario.tag,
        }
        row["label"], row["reason_code"] = _classify(row, active_settings)
        rows.append({field: row[field] for field in FIELDS})

    return rows


def write_outputs(
    rows: Sequence[dict[str, object]],
    output_base: Path,
    output_format: str,
) -> list[Path]:
    """Write CSV, JSONL, or both formats using a shared stable field order."""
    formats = ("csv", "jsonl") if output_format == "both" else (output_format,)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for file_format in formats:
        output_path = output_base.with_suffix(f".{file_format}")
        if file_format == "csv":
            with output_path.open("w", encoding="utf-8", newline="") as output_file:
                writer = csv.DictWriter(output_file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
        else:
            with output_path.open("w", encoding="utf-8", newline="\n") as output_file:
                for row in rows:
                    output_file.write(json.dumps(row, separators=(",", ":")) + "\n")
        written.append(output_path)

    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000, help="number of records (default: 1000)")
    parser.add_argument(
        "--format",
        choices=("csv", "jsonl", "both"),
        default="both",
        help="output format (default: both)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("ml") / "synthetic_transactions",
        help="output path without a file extension",
    )
    args = parser.parse_args(argv)

    try:
        rows = generate_rows(args.rows)
    except ValueError as exc:
        parser.error(str(exc))
    for output_path in write_outputs(rows, args.output, args.format):
        print(f"Wrote {len(rows)} rows to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
