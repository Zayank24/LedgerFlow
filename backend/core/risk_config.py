"""Configuration and decision types for transaction risk policy."""

from dataclasses import dataclass

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.core.enums import AccountStatus


@dataclass(frozen=True)
class StatusPolicy:
    """Operation permissions and amount limits for one account status.

    Amounts are integer cents. A ``None`` per-transaction limit means that
    operation has no amount cap; the daily volume cap applies across all
    transaction types for the account.
    """

    allow_deposit: bool
    allow_transfer: bool
    allow_withdraw: bool
    max_deposit_cents: int | None
    max_transfer_cents: int | None
    max_withdraw_cents: int | None
    daily_volume_cap_cents: int | None

    def __post_init__(self) -> None:
        """Reject negative caps so a misconfigured limit cannot be ambiguous."""
        for name in (
            "max_deposit_cents",
            "max_transfer_cents",
            "max_withdraw_cents",
            "daily_volume_cap_cents",
        ):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative or None.")


@dataclass(frozen=True)
class RiskDecision:
    """Structured result of evaluating a transaction against risk rules."""

    allowed: bool
    reason_code: str
    reason_message: str
    flags: tuple[str, ...] = ()


class RiskSettings(BaseSettings):
    """Environment-overridable velocity thresholds and account-status policy."""

    model_config = SettingsConfigDict(
        env_prefix="LEDGERFLOW_RISK_",
        extra="ignore",
        validate_default=True,
    )

    # Windows are in seconds; counts are the maximum transactions in each window.
    velocity_window_seconds: int = Field(default=3600, gt=0)
    velocity_max_tx_count: int = Field(default=10, gt=0)
    velocity_burst_window_seconds: int = Field(default=60, gt=0)
    velocity_burst_max_tx_count: int = Field(default=3, gt=0)
    high_value_review_threshold_cents: int = Field(default=500_000, ge=0)

    unverified: StatusPolicy = StatusPolicy(
        allow_deposit=True,
        allow_transfer=False,
        allow_withdraw=False,
        max_deposit_cents=100_000,
        max_transfer_cents=0,
        max_withdraw_cents=0,
        daily_volume_cap_cents=250_000,
    )
    verified: StatusPolicy = StatusPolicy(
        allow_deposit=True,
        allow_transfer=True,
        allow_withdraw=True,
        max_deposit_cents=2_000_000,
        max_transfer_cents=1_000_000,
        max_withdraw_cents=4_000_000,
        daily_volume_cap_cents=5_000_000,
    )
    under_review: StatusPolicy = StatusPolicy(
        allow_deposit=True,
        allow_transfer=True,
        allow_withdraw=False,
        max_deposit_cents=50_000,
        max_transfer_cents=25_000,
        max_withdraw_cents=0,
        daily_volume_cap_cents=100_000,
    )
    frozen: StatusPolicy = StatusPolicy(
        allow_deposit=False,
        allow_transfer=False,
        allow_withdraw=False,
        max_deposit_cents=0,
        max_transfer_cents=0,
        max_withdraw_cents=0,
        daily_volume_cap_cents=0,
    )

    def policy_for(self, status: AccountStatus | str) -> StatusPolicy:
        """Return the explicit policy for a status, failing closed otherwise."""
        status_value = status.value if isinstance(status, AccountStatus) else status
        if not isinstance(status_value, str):
            raise ValueError(f"Unsupported account status: {status!r}")

        key = status_value.strip().lower()
        policies = {
            AccountStatus.UNVERIFIED.value: self.unverified,
            AccountStatus.VERIFIED.value: self.verified,
            AccountStatus.UNDER_REVIEW.value: self.under_review,
            AccountStatus.FROZEN.value: self.frozen,
            # Closed accounts inherit the fully restrictive frozen policy.
            AccountStatus.CLOSED.value: self.frozen,
        }
        try:
            return policies[key]
        except KeyError as exc:
            raise ValueError(f"Unsupported account status: {status!r}") from exc


risk_settings = RiskSettings()
