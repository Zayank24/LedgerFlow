# Day 4: risk operations

Admin-only operations endpoints:

- `GET /admin/operations/cases` — flagged sandbox transactions, case totals, server-side search, filters, sort and pagination.
- `GET /admin/operations/cases/{transaction_id}` — transaction, accounts, original and subsequent risk assessments, ledger entries, resolution and advisory ML predictions.
- `POST /admin/operations/reviews/{review_id}/approve` and `.../reject` — requires a reason of 1–500 characters.

Pending reviews can be resolved once. Approval reuses the existing transaction, locks its review, transaction and accounts, checks current hard risk policies and available transfer funds, and creates exactly two zero-sum ledger entries. It updates both cached balances, the transaction and review state, and an audit record in the same database commit. Rejection creates no ledger entries and preserves a durable risk rejection for customer idempotency replays. Admins cannot resolve their own transactions. An automatic risk rejection has no manual review to resolve.

The rolling 24-hour volume check uses ledger posting time when available, with transaction creation time as a fallback for existing fixtures or legacy records. This avoids treating a released old hold as historical volume.

## ML

The operations endpoint calls `backend.services.ml_service.predict_transaction_risk` when Dullae's Day 4 ML code and the trained artifact are installed. It returns unavailable when the model cannot run; no synthetic predictions are fabricated. Each customer account involved in the transaction gets its own prediction.

Predictions reconstruct time-window features from historical transactions and use current account status and risk policy. They are advisory and are not stored as original transaction-time assessments. Model labels are synthetic rule-derived outcomes, not confirmed fraud labels. Manual approval can override soft holds, but never current hard account limits or insufficient balances.

Once the ML branch is reviewed and merged, install the ML requirements and train/export the model following its documentation. Do not load model files from untrusted sources.

## Validation

From the repository root:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest -q -rs
cd frontend
npm.cmd exec -- tsc --noEmit
```

The new tests use isolated SQLite databases; the production sandbox uses PostgreSQL row locks. Verify the live PostgreSQL workflow (including simultaneous approval attempts) before merging. Also test inference using the actual trained artifact, rather than only the adapter stub.

Local deposit testing requires exactly one CAD sandbox clearing account (see the Day 3 setup). This change does not modify existing customer records or introduce a database migration.
