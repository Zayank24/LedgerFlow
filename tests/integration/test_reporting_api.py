"""Read-only reporting contracts against an isolated sandbox database."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.auth import AuthenticatedUser, get_current_user
from backend.core.enums import AccountStatus, EntrySide, RiskDecision, TxStatus, TxType, UserRole
from backend.db import Base
from backend.models.accounts import Account, User
from backend.models.ledger import LedgerEntry, Transaction
from backend.models.risk import AuditLog, ReconciliationRun, Review, RiskAssessment
from backend.reporting import router
from backend.transactions import get_db_session


@pytest.fixture
def reporting_api(seed_clearing_account, monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    # don't make the tests depend on a locally trained ML artifact
    monkeypatch.setenv("LEDGERFLOW_ML_MODEL_PATH", str(tmp_path / "risk_model.joblib"))

    with Session(engine) as db:
        customer = User(email="reports-customer@example.com", password_hash="test")
        admin = User(email="reports-admin@example.com", password_hash="test", role=UserRole.ADMIN)
        db.add_all([customer, admin])
        db.flush()
        account = Account(
            owner_id=customer.id,
            status=AccountStatus.VERIFIED,
            currency="CAD",
            is_sandbox=True,
            cached_balance_cents=550,
        )
        second = Account(
            owner_id=customer.id,
            status=AccountStatus.VERIFIED,
            currency="CAD",
            is_sandbox=True,
            cached_balance_cents=0,
        )
        outside = Account(
            owner_id=customer.id,
            status=AccountStatus.VERIFIED,
            currency="CAD",
            is_sandbox=False,
            cached_balance_cents=9000,
        )
        db.add_all([account, second, outside])
        db.flush()
        clearing = seed_clearing_account(db)
        clearing.cached_balance_cents = -500

        def deposit(key, status, amount=100, destination=None, created_at=None):
            tx = Transaction(
                tx_type=TxType.DEPOSIT,
                status=status,
                currency="CAD",
                amount_cents=amount,
                source_account_id=None,
                destination_account_id=destination or account.id,
                idempotency_key=key,
                created_at=created_at or datetime.now(timezone.utc),
            )
            db.add(tx)
            db.flush()
            return tx

        posted = deposit("report-posted", TxStatus.POSTED, 500)
        db.add_all([
            LedgerEntry(
                transaction_id=posted.id, account_id=clearing.id,
                side=EntrySide.DEBIT, amount_cents=-500,
            ),
            LedgerEntry(
                transaction_id=posted.id, account_id=account.id,
                side=EntrySide.CREDIT, amount_cents=500,
            ),
        ])
        held = deposit("report-held", TxStatus.UNDER_REVIEW)
        manual = deposit("report-manual-rejected", TxStatus.REJECTED)
        rejected = deposit("report-auto-rejected", TxStatus.REJECTED)
        for tx, decision, code, model in [
            (held, RiskDecision.REVIEW, "velocity_burst_exceeded", "rules-only-v1"),
            (manual, RiskDecision.REVIEW, "velocity_burst_exceeded", "rules-only-v1"),
            (manual, RiskDecision.REJECT, "manual_review_rejected", "manual-review-v1"),
            (rejected, RiskDecision.REJECT, "transaction_cap_exceeded", "rules-only-v1"),
        ]:
            db.add(RiskAssessment(
                transaction_id=tx.id,
                model_version=model,
                decision=decision,
                risk_score=0.5,
                reason_code=code,
                reason_message=code,
            ))
        db.add_all([
            Review(transaction_id=held.id, status="pending"),
            Review(transaction_id=manual.id, status="rejected", reviewer_id=admin.id),
        ])
        # these records should not appear in the 30-day sandbox metrics
        deposit("report-outside", TxStatus.REJECTED, destination=outside.id)
        deposit("report-old", TxStatus.REJECTED, created_at=datetime.now(timezone.utc) - timedelta(days=45))

        db.add(ReconciliationRun(
            status="completed",
            checked_accounts=3,
            mismatched_accounts=1,
            discrepancy_cents=50,
            report_json=json.dumps({
                "external_mismatches": [{"reference": "demo-external-record"}],
                "api_key": "never-return-this",
            }),
        ))
        db.add_all([
            AuditLog(
                actor_user_id=admin.id,
                action="transaction.review.rejected",
                entity_type="transaction",
                entity_id=str(manual.id),
                metadata_json=json.dumps({"notes": "Sandbox test", "token": "never-return-this"}),
                created_at=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc),
            ),
            AuditLog(
                actor_user_id=None,
                action="reconciliation.completed",
                entity_type="reconciliation",
                entity_id="demo-run",
                metadata_json="{}",
                created_at=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
            ),
        ])
        ids = {
            "account": str(account.id),
            "second": str(second.id),
            "clearing": str(clearing.id),
            "manual": str(manual.id),
        }
        users = {
            "customer": AuthenticatedUser(id=customer.id, email=customer.email, role=UserRole.CUSTOMER),
            "admin": AuthenticatedUser(id=admin.id, email=admin.email, role=UserRole.ADMIN),
        }
        db.commit()

    state = {"role": "admin"}
    app = FastAPI()
    app.include_router(router)

    def current_user():
        return users[state["role"]]

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_db_session] = session

    with TestClient(app) as client:
        yield client, engine, ids, state, tmp_path
    engine.dispose()


def test_reconciliation_snapshot_uses_posted_entries_and_includes_clearing(reporting_api):
    client, engine, ids, _, _ = reporting_api
    response = client.get("/admin/reporting/reconciliation/snapshot")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total_accounts"] == 3
    assert data["mismatched_accounts"] == 1
    assert data["currencies"][0]["absolute_discrepancy_cents"] == 50
    by_id = {row["account_id"]: row for row in data["items"]}
    assert by_id[ids["account"]]["ledger_cents"] == 500
    assert by_id[ids["account"]]["cached_cents"] == 550
    assert by_id[ids["clearing"]]["ledger_cents"] == -500
    assert by_id[ids["clearing"]]["kind"] == "clearing"

    filtered = client.get("/admin/reporting/reconciliation/snapshot?mismatches_only=true")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert len(filtered.json()["items"]) == 1

    # a diagnostic must not repair or write reconciliation runs
    with Session(engine) as db:
        assert db.get(Account, UUID(ids["account"])).cached_balance_cents == 550
        assert len(db.scalars(select(ReconciliationRun)).all()) == 1


def test_opposite_differences_do_not_cancel_absolute_discrepancy(reporting_api):
    client, engine, ids, _, _ = reporting_api
    with Session(engine) as db:
        db.get(Account, UUID(ids["second"])).cached_balance_cents = -50
        db.commit()
    data = client.get("/admin/reporting/reconciliation/snapshot").json()
    assert data["mismatched_accounts"] == 2
    assert data["currencies"][0]["net_discrepancy_cents"] == 0
    assert data["currencies"][0]["absolute_discrepancy_cents"] == 100


def test_run_history_reads_external_reports_and_redacts_credentials(reporting_api):
    client, _, _, _, _ = reporting_api
    response = client.get("/admin/reporting/reconciliation/runs")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["report"]["external_mismatches"][0]["reference"] == "demo-external-record"
    assert data["items"][0]["report"]["api_key"] == "[redacted]"
    assert "never-return-this" not in response.text


def test_audit_search_filters_dates_actions_and_actor(reporting_api):
    client, _, ids, _, _ = reporting_api
    response = client.get("/admin/reporting/audit-logs", params={
        "q": ids["manual"],
        "action": "transaction.review.rejected",
        "entity_type": "transaction",
        "from_date": "2026-12-31",
        "to_date": "2026-12-31",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["actor_email"] == "reports-admin@example.com"
    assert data["items"][0]["metadata"]["token"] == "[redacted]"
    assert "never-return-this" not in response.text
    actor = client.get("/admin/reporting/audit-logs?q=reports-admin")
    assert actor.json()["total"] == 1
    page = client.get("/admin/reporting/audit-logs?limit=1&offset=1&sort=newest")
    assert page.status_code == 200
    assert page.json()["total"] == 2
    assert page.json()["items"][0]["actor_email"] is None


def test_invalid_audit_date_range_fails(reporting_api):
    client, _, _, _, _ = reporting_api
    assert client.get("/admin/reporting/audit-logs?from_date=2026-12-31&to_date=2026-12-30").status_code == 422


def test_metrics_count_distinct_flags_and_exclude_non_sandbox_and_old_rows(reporting_api):
    client, _, _, _, _ = reporting_api
    response = client.get("/admin/reporting/metrics?days=30")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total_transactions"] == 4
    assert data["flagged_transactions"] == 3
    assert data["flagged_rate"] == 0.75
    assert data["rejection_rate"] == 0.5
    assert data["transaction_counts"]["posted"] == 1
    assert data["review_counts"]["pending"] == 1
    assert data["review_counts"]["rejected"] == 1
    assert data["auto_rejected"] == 1
    assert data["posted_volume_cents"]["CAD"] == 500
    assert sum(row["count"] for row in data["reasons"]) == 3
    assert data["model"] is None


def test_model_metrics_read_real_metadata_not_fabricated_prediction(reporting_api):
    client, _, _, _, tmp_path = reporting_api
    labels = ["allow", "pending_review", "reject"]
    metadata = {
        "model_name": "demo-model",
        "class_order": labels,
        "dataset_row_count": 15,
        "split_row_counts": {"train": 12, "test": 3},
        "metrics": {
            "demo-model": {
                "macro_f1": 1.0,
                "roc_auc_ovr_macro": 1.0,
                "log_loss": 0.1,
                "test_sample_count": 3,
                "classification_report": {
                    "accuracy": 1.0,
                    **{label: {"precision": 1, "recall": 1, "f1-score": 1, "support": 1} for label in labels},
                },
                "confusion_matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            }
        },
    }
    (tmp_path / "model_metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    response = client.get("/admin/reporting/metrics")
    assert response.status_code == 200, response.text
    model = response.json()["model"]
    assert model["selected_model"] == "demo-model"
    assert model["models"][0]["macro_f1"] == 1
    assert model["artifact_present"] is False


def test_reporting_endpoints_are_admin_only(reporting_api):
    client, _, _, state, _ = reporting_api
    state["role"] = "customer"
    for path in (
        "/admin/reporting/reconciliation/snapshot",
        "/admin/reporting/reconciliation/runs",
        "/admin/reporting/audit-logs",
        "/admin/reporting/metrics",
    ):
        assert client.get(path).status_code == 403
