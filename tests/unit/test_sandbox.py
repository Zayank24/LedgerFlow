from copy import deepcopy

import pytest

from backend.services.sandbox_service import SCENARIOS, list_scenarios, run_scenario


def _baseline():
    internal = [
        {
            "transaction_id": f"txn-{index}",
            "amount_cents": 1000 * index,
            "currency": "CAD",
            "status": "posted",
        }
        for index in range(1, 4)
    ]
    external = [
        {
            "external_ref_id": f"ext-{index}",
            "transaction_id": f"txn-{index}",
            "amount_cents": 1000 * index,
            "currency": "CAD",
            "status": "posted",
            "settled_at": f"2025-01-15T10:0{index}:00Z",
        }
        for index in range(1, 4)
    ]
    return internal, external


def test_list_scenarios_returns_expected_catalog():
    scenarios = list_scenarios()

    assert {
        scenario["name"]: scenario["expected_mismatch_type"]
        for scenario in scenarios
    } == {
        "duplicate_webhook": "duplicate_settlement",
        "amount_tamper": "amount_mismatch",
        "status_drift": "status_mismatch",
        "timeout_before_settlement": "missing_external",
        "missing_internal_record": "missing_internal",
        "currency_drift": "currency_mismatch",
    }
    assert all(
        {"name", "description", "expected_mismatch_type"} <= scenario.keys()
        for scenario in scenarios
    )


@pytest.mark.parametrize(
    ("name", "expected_type"),
    [
        ("duplicate_webhook", "duplicate_settlement"),
        ("amount_tamper", "amount_mismatch"),
        ("status_drift", "status_mismatch"),
        ("timeout_before_settlement", "missing_external"),
        ("missing_internal_record", "missing_internal"),
        ("currency_drift", "currency_mismatch"),
    ],
)
def test_run_scenario_injects_expected_mismatch_without_mutating_inputs(
    name, expected_type
):
    internal, external = _baseline()
    original_internal = deepcopy(internal)
    original_external = deepcopy(external)

    result = run_scenario(name, internal, external, actor="demo-user")

    assert result["scenario"]["expected_mismatch_type"] == expected_type
    assert {
        mismatch["mismatch_type"]
        for mismatch in result["reconciliation"]["mismatches"]
    } == {expected_type}
    assert internal == original_internal
    assert external == original_external
    assert result["audit_event"]["action"] == "sandbox.scenario_executed"
    assert result["audit_event"]["scenario_name"] == name
    assert result["audit_event"]["actor"] == "demo-user"
    assert result["audit_event"]["mismatch_count"] == 1
    assert result["audit_event"]["timestamp"]
    repeated = run_scenario(name, internal, external, actor="demo-user")
    assert repeated["reconciliation"] == result["reconciliation"]


def test_unknown_scenario_raises_value_error():
    internal, external = _baseline()

    with pytest.raises(ValueError, match="Unknown reconciliation scenario"):
        run_scenario("not-a-scenario", internal, external)


def test_scenario_metadata_is_not_shared_with_registry():
    scenario = list_scenarios()[0]
    scenario["description"] = "modified"

    assert SCENARIOS[scenario["name"]]["description"] != "modified"
