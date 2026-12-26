"""Unit tests for risk policy lookup and settings validation."""

import pytest
from pydantic import ValidationError

from backend.core.enums import AccountStatus
from backend.core.risk_config import RiskDecision, RiskSettings, StatusPolicy


def test_policy_for_accepts_account_status_and_normalized_string():
    settings = RiskSettings()

    assert settings.policy_for(AccountStatus.VERIFIED) == settings.verified
    assert settings.policy_for(" UNDER_REVIEW ") == settings.under_review
    assert settings.policy_for(AccountStatus.CLOSED) == settings.frozen


def test_policy_for_rejects_unknown_status_instead_of_granting_unverified_access():
    settings = RiskSettings()

    with pytest.raises(ValueError, match="Unsupported account status"):
        settings.policy_for("unexpected")


def test_status_policy_rejects_negative_caps():
    with pytest.raises(ValueError, match="max_transfer_cents"):
        StatusPolicy(
            allow_deposit=True,
            allow_transfer=True,
            allow_withdraw=True,
            max_deposit_cents=None,
            max_transfer_cents=-1,
            max_withdraw_cents=None,
            daily_volume_cap_cents=None,
        )


def test_risk_settings_validate_velocity_windows_and_thresholds():
    with pytest.raises(ValidationError):
        RiskSettings(velocity_window_seconds=0)

    with pytest.raises(ValidationError):
        RiskSettings(high_value_review_threshold_cents=-1)


def test_risk_settings_read_environment_overrides(monkeypatch):
    monkeypatch.setenv("LEDGERFLOW_RISK_VELOCITY_MAX_TX_COUNT", "7")

    assert RiskSettings().velocity_max_tx_count == 7


def test_risk_decision_has_a_clean_immutable_flags_default():
    decision = RiskDecision(
        allowed=False,
        reason_code="account_frozen",
        reason_message="Frozen accounts cannot transact.",
    )

    assert decision.allowed is False
    assert decision.reason_code == "account_frozen"
    assert decision.reason_message == "Frozen accounts cannot transact."
    assert decision.flags == ()
