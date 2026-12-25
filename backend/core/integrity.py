from dataclasses import dataclass
from uuid import UUID

from backend.core.enums import AccountStatus, EntrySide, TxType

#ledger integrity class containing errors raised for invalid ledger operations
class LedgerIntegrityError(ValueError):
    """Raised when a ledger invariant or permission rule is violated."""


#proposed entry class containing a single account leg before posting
@dataclass(frozen=True)
class ProposedEntry:
    account_id: UUID
    side: EntrySide
    amount_cents: int  # Signed: negative for debit/outflow, positive for credit/inflow


#validate that ledger entries contain at least two nonzero legs that sum to zero
def validate_zero_sum_entries(entries: list[ProposedEntry]) -> None:
    if len(entries) < 2:
        raise LedgerIntegrityError("Double-entry posting requires at least two entries.")
    if any(e.amount_cents == 0 for e in entries):
        raise LedgerIntegrityError("Ledger entries cannot have zero amount.")
    total = sum(e.amount_cents for e in entries)
    if total != 0:
        raise LedgerIntegrityError(f"Entries must sum to 0 cents; got {total}.")


#assert that an account status permits the requested transaction type
def assert_account_allowed(status: AccountStatus, tx_type: TxType) -> None:
    if tx_type == TxType.TRANSFER:
        if status in (AccountStatus.FROZEN, AccountStatus.UNVERIFIED):
            raise LedgerIntegrityError(f"Transfers disallowed for account status: {status}")
    elif tx_type == TxType.WITHDRAWAL:
        if status != AccountStatus.VERIFIED:
            raise LedgerIntegrityError(f"Withdrawals require verified account; got: {status}")
    elif tx_type == TxType.DEPOSIT:
        if status == AccountStatus.FROZEN:
            raise LedgerIntegrityError("Deposits disallowed for frozen account.")


#build the source and destination legs for a valid transfer
def build_transfer_entries(
    source_account_id: UUID,
    destination_account_id: UUID,
    amount_cents: int,
) -> list[ProposedEntry]:
    if source_account_id == destination_account_id:
        raise LedgerIntegrityError("Source and destination accounts must differ.")
    if amount_cents <= 0:
        raise LedgerIntegrityError("Transfer amount must be positive integer cents.")

    entries = [
        ProposedEntry(account_id=source_account_id, side=EntrySide.DEBIT, amount_cents=-amount_cents),
        ProposedEntry(account_id=destination_account_id, side=EntrySide.CREDIT, amount_cents=amount_cents),
    ]
    validate_zero_sum_entries(entries)
    return entries 