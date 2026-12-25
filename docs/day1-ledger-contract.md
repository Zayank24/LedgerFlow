# Day 1 Ledger Contract

LedgerFlow uses a double-entry ledger. Every transaction is represented by at least two
ledger entries, and the sum of debit and credit amounts must be exactly zero.

## Invariants

- Amounts must be finite, positive decimal values.
- Debit entries increase the ledger net; credit entries decrease it.
- A transaction with no entries or a non-zero net is rejected.
- Idempotency keys must be non-empty strings of at most 255 characters.
- A posting actor must own the account unless an explicitly allowed service account is used.

## Core Types

- `AccountStatus`: pending verification, active, suspended, or closed.
- `TxType`: deposit, withdrawal, transfer, reversal, fee, or adjustment.
- `TxStatus`: pending, posted, failed, or reversed.
- `RiskDecision`: allow, review, or decline.
- `EntryDirection`: debit or credit.
