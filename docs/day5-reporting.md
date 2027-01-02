# Day 5: reconciliation dashboard, sandbox analytics and audit history

## Ownership

Dullae's comparison, CSV generation, failure injection and compensation services are used unchanged. The integration adds authenticated routes, run filtering, session audit history and the frontend. Compensation creates an in-memory simulated adjustment, not a durable ledger transaction.

## Admin API contract

All routes require the existing server-side admin role check.

- `GET /admin/reporting/reconciliation/snapshot?mismatches_only=false&limit=50&offset=0` compares the current cached account projection against the signed sum of posted ledger entries. Includes all sandbox accounts and system clearing accounts. Difference is cache minus ledger; absolute discrepancies are summed separately by currency so signs cannot hide mismatches. This diagnostic is not an external reconciliation run. Summary and page are separate reads, so results can change during concurrent posting.
- `GET /admin/reporting/reconciliation/runs?limit=20&offset=0` reads existing `ReconciliationRun` records. It displays engine-reported status, checked and mismatched accounts, discrepancy cents and the decoded `report_json`. The reporting layer redacts credential-shaped metadata fields and never invents missing results.
- `GET /admin/reporting/metrics?days=30` counts persisted customer sandbox deposits and transfers created in a rolling window. Current transaction states are grouped; risk flags are distinct per transaction based on its first non-manual review/reject assessment. Automatic rejections have no manual review. The denominator excludes non-persisted validation failures and compensation transactions. Gross posted transaction value is grouped by currency. Model evaluation is read from the metadata next to the configured ML artifact, if present. It represents synthetic outcomes, not measured real fraud detection or production request latency.
- `GET /admin/reporting/audit-logs?q=&action=&entity_type=&from_date=&to_date=&sort=newest&limit=50&offset=0` supports case-insensitive literal substring search across audit ID, actor ID/email, action, entity type and ID; filters and pagination apply on the server. Date filters are inclusive UTC dates. Structured metadata is displayed read-only; credential-shaped keys are redacted. Free-text notes should not include secrets.

## Frontend

Admin tabs: Operations, Verification, Accounts, Reconciliation, Sandbox, Analytics, Audit logs. The customer Sandbox replaces its previous placeholder; the old nonfunctional customer Operations tab is removed because admin operations are privileged.

Sandbox scenarios use authenticated transaction endpoints and the user's own CAD accounts only. They do not change account policy, inject database discrepancies or simulate a successful response. A run submits up to four requests after explicit confirmation. The duplicate test reuses the exact request body and key. Ambiguous failures pause the run and permit a same-key retry. Client-observed timing is only a browser round-trip measurement. Leaving the screen stops upcoming requests; an in-flight request may already have committed, so check history before repeating it.

## Integrated settlement reconciliation

- All reconciliation and failure-scenario routes require the existing server-side administrator role. The authenticated email is used for engine audit attribution; the old optional client actor field is ignored.
- `POST /reconciliation/run` compares internal DB transactions against the external CSV. `?mode=demo` compares fresh, clearly synthetic CAD records and includes an amount discrepancy suitable for demonstrating compensation. It does not insert those records into the database.
- `GET /reconciliation/runs` returns recent run summaries. `GET /reconciliation/mismatches?run_id=&status=&mismatch_type=&offset=0&limit=26` filters one run and pages mismatches.
- `POST /reconciliation/mismatches/{id}/compensate` accepts a required reason. Only eligible open amount discrepancies with equal currencies can create an adjustment; the existing service prevents duplicate entries. A changed amount cannot silently reuse an earlier adjustment. Repeated resolutions of the same mismatch return 409. No durable ledger posting or cached balance change is implied.
- Admin Sandbox loads the engine catalog and executes all six existing failure scenarios on a copied baseline. It shows the actual mismatch results and client-observed round-trip timing.
- `GET /reconciliation/audit-events` provides search, action/entity/date filters, ordering and pagination for run, compensation and sandbox events. Audit Logs has separate Database history and Engine session views. Session records are process-local, not durable, and reset on backend restart; do not run multiple workers and expect consistent session history.
- Since the shipped external CSV uses synthetic IDs, a local database comparison may have few or no matched records. The aggregate raw net difference is a count of cents across record currencies, not a converted monetary amount. The sample comparison is separate from the live balance diagnostic.

## Validation

From the repository root, run the full backend tests in the Python 3.13 ML-compatible environment, including the reporting tests and authenticated reconciliation API tests. Existing Day 5 engine tests are retained, with test-only authentication added; new coverage checks actor integrity, access control, demo run filtering, audit searching, and changed-amount conflicts. Then run the frontend TypeScript check.

In the admin UI, run a sample comparison, inspect its amount mismatch, enter a reason and confirm a simulated adjustment. Verify the discrepancy is resolved and database balances are unchanged. Execute all six failure scenarios and locate their audit events. Verify a customer token cannot access engine or reporting APIs. The customer Sandbox continues to test the actual deposit/transfer API with owned simulated accounts.
