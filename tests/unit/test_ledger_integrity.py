"""Unit tests for double-entry balance rules and account transaction permissions."""

from uuid import uuid4
import pytest

from backend.core.enums import AccountStatus, EntrySide, TxType
from backend.core.integrity import (
    LedgerIntegrityError,
    ProposedEntry,
    assert_account_allowed,
    build_transfer_entries,
    validate_zero_sum_entries,
)


#test that a transfer creates balanced debit and credit ledger entries
def test_transfer_entries_are_zero_sum():
    src, dst = uuid4(), uuid4()
    entries = build_transfer_entries(src, dst, 25_000)
    assert sum(e.amount_cents for e in entries) == 0
    assert entries[0].amount_cents == -25_000
    assert entries[1].amount_cents == 25_000


#test that transferring funds to the same account is rejected
def test_reject_self_transfer():
    acct = uuid4()
    with pytest.raises(LedgerIntegrityError):
        build_transfer_entries(acct, acct, 1_000)


#test that transfer amounts must be positive
def test_reject_non_positive_amount():
    with pytest.raises(LedgerIntegrityError):
        build_transfer_entries(uuid4(), uuid4(), 0)


#test that unbalanced ledger entries are rejected
def test_unbalanced_entries_raise():
    entries = [
        ProposedEntry(account_id=uuid4(), side=EntrySide.DEBIT, amount_cents=-10_000),
        ProposedEntry(account_id=uuid4(), side=EntrySide.CREDIT, amount_cents=9_999),
    ]
    with pytest.raises(LedgerIntegrityError):
        validate_zero_sum_entries(entries)


@pytest.mark.parametrize(
    "status,tx_type,should_allow",
    [
        (AccountStatus.UNVERIFIED, TxType.TRANSFER, False),
        (AccountStatus.FROZEN, TxType.TRANSFER, False),
        (AccountStatus.VERIFIED, TxType.TRANSFER, True),
        (AccountStatus.UNDER_REVIEW, TxType.TRANSFER, True),
        (AccountStatus.UNDER_REVIEW, TxType.WITHDRAWAL, False),
        (AccountStatus.FROZEN, TxType.DEPOSIT, False),
    ],
)
#test that account status permits or rejects each transaction type
def test_account_permissions(status, tx_type, should_allow):
    if should_allow:
        assert_account_allowed(status, tx_type)
    else:
        with pytest.raises(LedgerIntegrityError):
            assert_account_allowed(status, tx_type)