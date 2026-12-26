"""PostgreSQL concurrency tests for account locks and idempotent posting.

Run against the Docker PostgreSQL database with
LEDGERFLOW_POSTGRES_TESTS=1 set. Each test uses its own SQLAlchemy session;
test-owned users, accounts, transactions, and ledger rows are cleaned up after
the module finishes.
"""

from concurrent.futures import ThreadPoolExecutor
from collections.abc import Iterator
from dataclasses import dataclass
import os
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.core.enums import AccountStatus, EntrySide, TxStatus, TxType
from backend.db import Base, get_engine
from backend.models import Account, IdempotencyRecord, LedgerEntry, Transaction, User
from backend.schemas.transactions import TransactionRead, TransferRequest
from backend.services.transaction_service import (
    InsufficientFundsError,
    create_transfer,
)


@dataclass(frozen=True)
class ConcurrencyScenario:
    engine: Engine
    user_id: UUID
    account_ids: dict[str, UUID]
    clearing_account_id: UUID
    key_prefix: str


@pytest.fixture(scope="module")
def postgres_scenario(
    seed_clearing_account,
) -> Iterator[ConcurrencyScenario]:
    """Prepare isolated test data on the local Docker PostgreSQL instance."""
    if os.environ.get("LEDGERFLOW_POSTGRES_TESTS") != "1":
        pytest.skip("Set LEDGERFLOW_POSTGRES_TESTS=1 to run PostgreSQL concurrency tests.")

    try:
        engine = get_engine()
    except KeyError:
        pytest.fail(
            "POSTGRES_PASSWORD is required to connect to the Docker database."
        )
    if (
        engine.dialect.name != "postgresql"
        or engine.url.host not in {"localhost", "127.0.0.1"}
        or engine.url.port != 5432
        or engine.url.database != "ledgerflow"
    ):
        pytest.fail(
            "Concurrency tests require the Docker PostgreSQL database at "
            "localhost:5432/ledgerflow."
        )

    try:
        with engine.connect() as connection:
            connection.execute(select(1))
        Base.metadata.create_all(engine)
    except SQLAlchemyError as exc:
        pytest.fail(
            "Could not connect to Docker PostgreSQL. Start the db service with "
            "`docker compose up -d db` and verify POSTGRES_PASSWORD in .env. "
            f"Database error: {exc}"
        )

    key_prefix = f"concurrency-{uuid4().hex}"
    initial_balances = {
        "withdrawal_source": 1000,
        "withdrawal_destination": 0,
        "opposing_a": 500,
        "opposing_b": 500,
        "idempotent_source": 1000,
        "idempotent_destination": 0,
    }

    with Session(engine) as db:
        user = User(
            email=f"{key_prefix}@example.test",
            password_hash="integration-test-password-hash",
        )
        db.add(user)
        db.flush()

        accounts = {
            name: Account(
                owner_id=user.id,
                currency="CAD",
                status=AccountStatus.VERIFIED,
                is_sandbox=True,
                cached_balance_cents=balance,
            )
            for name, balance in initial_balances.items()
        }
        db.add_all(accounts.values())
        db.flush()

        clearing = seed_clearing_account(db, "CAD")
        initial_clearing_ledger_total = db.scalar(
            select(
                func.coalesce(func.sum(LedgerEntry.amount_cents), 0)
            ).where(LedgerEntry.account_id == clearing.id)
        )
        if clearing.cached_balance_cents != initial_clearing_ledger_total:
            pytest.fail(
                "The Docker database's clearing account is already out of sync "
                "with its ledger entries."
            )

        for name, balance in initial_balances.items():
            if balance == 0:
                continue

            opening = Transaction(
                tx_type=TxType.DEPOSIT,
                status=TxStatus.POSTED,
                currency="CAD",
                amount_cents=balance,
                source_account_id=None,
                destination_account_id=accounts[name].id,
                idempotency_key=f"{key_prefix}-opening-{name}",
            )
            db.add(opening)
            db.flush()
            db.add_all(
                [
                    LedgerEntry(
                        transaction_id=opening.id,
                        account_id=clearing.id,
                        side=EntrySide.DEBIT,
                        amount_cents=-balance,
                    ),
                    LedgerEntry(
                        transaction_id=opening.id,
                        account_id=accounts[name].id,
                        side=EntrySide.CREDIT,
                        amount_cents=balance,
                    ),
                ]
            )
            clearing.cached_balance_cents -= balance

        db.commit()

        scenario = ConcurrencyScenario(
            engine=engine,
            user_id=user.id,
            account_ids={name: account.id for name, account in accounts.items()},
            clearing_account_id=clearing.id,
            key_prefix=key_prefix,
        )

    try:
        yield scenario
    finally:
        with Session(engine) as db:
            test_transactions = db.scalars(
                select(Transaction).where(
                    Transaction.idempotency_key.like(f"{key_prefix}%")
                )
            ).all()
            transaction_ids = [transaction.id for transaction in test_transactions]
            consistency_errors = []

            if transaction_ids:
                test_entries = db.scalars(
                    select(LedgerEntry).where(
                        LedgerEntry.transaction_id.in_(transaction_ids)
                    )
                ).all()
                clearing_delta = sum(
                    entry.amount_cents
                    for entry in test_entries
                    if entry.account_id == scenario.clearing_account_id
                )

                # Check every transaction and account created by this test module.
                for transaction in test_transactions:
                    transaction_total = sum(
                        entry.amount_cents
                        for entry in test_entries
                        if entry.transaction_id == transaction.id
                    )
                    if transaction_total != 0:
                        consistency_errors.append(
                            f"Transaction {transaction.id} is not zero-sum."
                        )

                for account_id in scenario.account_ids.values():
                    account = db.get(Account, account_id)
                    if account is None:
                        continue
                    ledger_total = db.scalar(
                        select(
                            func.coalesce(func.sum(LedgerEntry.amount_cents), 0)
                        ).where(LedgerEntry.account_id == account_id)
                    )
                    if account.cached_balance_cents != ledger_total:
                        consistency_errors.append(
                            f"Cached balance is inconsistent for account {account_id}."
                        )

                clearing = db.get(Account, scenario.clearing_account_id)
                if clearing is not None:
                    clearing_ledger_total = db.scalar(
                        select(
                            func.coalesce(func.sum(LedgerEntry.amount_cents), 0)
                        ).where(
                            LedgerEntry.account_id == scenario.clearing_account_id
                        )
                    )
                    if clearing.cached_balance_cents != clearing_ledger_total:
                        consistency_errors.append(
                            "Clearing account balance changed inconsistently."
                        )

                db.query(IdempotencyRecord).filter(
                    IdempotencyRecord.transaction_id.in_(transaction_ids)
                ).delete(synchronize_session=False)
                db.query(LedgerEntry).filter(
                    LedgerEntry.transaction_id.in_(transaction_ids)
                ).delete(synchronize_session=False)
                db.query(Transaction).filter(
                    Transaction.id.in_(transaction_ids)
                ).delete(synchronize_session=False)

                if clearing is not None:
                    clearing.cached_balance_cents -= clearing_delta

            db.query(Account).filter(
                Account.id.in_(scenario.account_ids.values())
            ).delete(synchronize_session=False)
            db.query(User).filter(User.id == scenario.user_id).delete(
                synchronize_session=False
            )
            db.commit()

        assert not consistency_errors, "\n".join(consistency_errors)


def _run_transfers_concurrently(
    scenario: ConcurrencyScenario,
    payloads: list[TransferRequest],
) -> list[TransactionRead | InsufficientFundsError]:
    """Start transfers together, each in its own PostgreSQL session."""
    barrier = Barrier(len(payloads))

    def run(payload: TransferRequest):
        with Session(scenario.engine) as db:
            barrier.wait(timeout=15)
            try:
                return create_transfer(db, scenario.user_id, payload)
            except InsufficientFundsError as exc:
                return exc

    with ThreadPoolExecutor(max_workers=len(payloads)) as executor:
        futures = [executor.submit(run, payload) for payload in payloads]
        return [future.result(timeout=30) for future in futures]


def _transfer_payload(
    scenario: ConcurrencyScenario,
    source: str,
    destination: str,
    amount_cents: int,
    key_suffix: str,
) -> TransferRequest:
    """Build a transfer request using accounts and a unique test-scoped key."""
    return TransferRequest(
        source_account_id=scenario.account_ids[source],
        destination_account_id=scenario.account_ids[destination],
        amount_cents=amount_cents,
        currency="CAD",
        idempotency_key=f"{scenario.key_prefix}-{key_suffix}",
    )


def test_concurrent_transfers_cannot_overdraw_source(postgres_scenario):
    """Two 800-cent transfers from 1000 cents must serialize safely."""
    scenario = postgres_scenario
    payloads = [
        _transfer_payload(
            scenario,
            "withdrawal_source",
            "withdrawal_destination",
            800,
            f"overdraw-{index}",
        )
        for index in range(2)
    ]

    results = _run_transfers_concurrently(scenario, payloads)
    posted = [result for result in results if not isinstance(result, Exception)]
    rejected = [
        result
        for result in results
        if isinstance(result, InsufficientFundsError)
    ]

    assert len(posted) == 1
    assert posted[0].status == TxStatus.POSTED
    assert len(rejected) == 1

    with Session(scenario.engine) as db:
        source = db.get(Account, scenario.account_ids["withdrawal_source"])
        assert source is not None
        assert source.cached_balance_cents == 200
        assert source.cached_balance_cents >= 0


def test_opposing_transfers_complete_without_deadlocking(postgres_scenario):
    """Transfers in opposite directions should acquire account locks consistently."""
    scenario = postgres_scenario
    payloads = [
        _transfer_payload(
            scenario,
            "opposing_a",
            "opposing_b",
            200,
            "opposing-a-to-b",
        ),
        _transfer_payload(
            scenario,
            "opposing_b",
            "opposing_a",
            200,
            "opposing-b-to-a",
        ),
    ]

    results = _run_transfers_concurrently(scenario, payloads)

    assert all(result.status == TxStatus.POSTED for result in results)


def test_concurrent_identical_requests_replay_one_transaction(postgres_scenario):
    """Concurrent retries with one key must create only one transaction and entry pair."""
    scenario = postgres_scenario
    payload = _transfer_payload(
        scenario,
        "idempotent_source",
        "idempotent_destination",
        250,
        "idempotent-replay",
    )

    results = _run_transfers_concurrently(scenario, [payload, payload])

    assert results[0].id == results[1].id
    assert all(result.status == TxStatus.POSTED for result in results)

    with Session(scenario.engine) as db:
        transaction_count = db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.idempotency_key == payload.idempotency_key
            )
        )
        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.transaction_id == results[0].id
            )
        ).all()
        idempotency_record_count = db.scalar(
            select(func.count(IdempotencyRecord.id)).where(
                IdempotencyRecord.transaction_id == results[0].id
            )
        )

    assert transaction_count == 1
    assert idempotency_record_count == 1
    assert len(entries) == 2
    assert sum(entry.amount_cents for entry in entries) == 0
