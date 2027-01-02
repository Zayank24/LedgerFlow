"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "./api";
import SettlementReconciliation from "./SettlementReconciliation";

type BalanceRow = {
  account_id: string;
  email: string | null;
  kind: string;
  status: string;
  currency: string;
  ledger_cents: number;
  cached_cents: number;
  delta_cents: number;
};

type CurrencySummary = {
  currency: string;
  accounts: number;
  mismatched_accounts: number;
  absolute_discrepancy_cents: number;
  net_discrepancy_cents: number;
};

type Snapshot = {
  snapshot_at: string;
  total_accounts: number;
  mismatched_accounts: number;
  currencies: CurrencySummary[];
  items: BalanceRow[];
  total: number;
};

type Run = {
  id: string;
  status: string;
  discrepancy_cents: number;
  checked_accounts: number;
  mismatched_accounts: number;
  report: unknown;
  created_at: string;
};

type RunList = { items: Run[]; total: number };

const PAGE = 25;
const RUN_PAGE = 10;
const button = "rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm disabled:opacity-50";
const panel = "rounded-xl border border-gray-200 bg-white p-6";

function money(cents: number, currency: string) {
  return new Intl.NumberFormat("en-CA", { style: "currency", currency }).format(cents / 100);
}

function errorText(err: unknown) {
  return err instanceof Error ? err.message : "Unable to load reconciliation data.";
}

export default function ReconciliationDashboard({ token }: { token: string }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [runs, setRuns] = useState<RunList | null>(null);
  const [mismatches, setMismatches] = useState(false);
  const [offset, setOffset] = useState(0);
  const [runOffset, setRunOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [runsLoading, setRunsLoading] = useState(true);
  const [error, setError] = useState("");
  const [runError, setRunError] = useState("");

  // check current balances without modifying the ledger
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({
      mismatches_only: String(mismatches),
      limit: String(PAGE),
      offset: String(offset),
    });

    apiRequest<Snapshot>(
      `/admin/reporting/reconciliation/snapshot?${params}`,
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setSnapshot(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setSnapshot(null);
          setError(errorText(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [token, mismatches, offset, refresh]);

  // load completed or failed runs recorded by the engine
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<RunList>(
      `/admin/reporting/reconciliation/runs?limit=${RUN_PAGE}&offset=${runOffset}`,
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setRuns(data);
          setRunError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setRuns(null);
          setRunError(errorText(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setRunsLoading(false);
      });
    return () => controller.abort();
  }, [token, runOffset, refresh]);

  function reload() {
    setLoading(true);
    setRunsLoading(true);
    setRefresh((value) => value + 1);
  }

  return (
    <div className="space-y-8">
      <SettlementReconciliation token={token} />
      <div className="border-t border-gray-300 pt-6" />
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Ledger balance diagnostics</h2>
          <p className="mt-1 text-sm text-gray-500">Compare posted ledger balances with cached account balances.</p>
        </div>
        <button className={button} disabled={loading || runsLoading} onClick={reload}>Refresh balance diagnostics</button>
      </header>

      {error && <p role="alert" className="rounded-lg bg-red-50 p-4 text-sm text-red-700">{error}</p>}
      <div className="grid gap-4 sm:grid-cols-3">
        <div className={panel}>
          <p className="text-sm text-gray-500">Sandbox accounts</p>
          <p className="mt-3 text-3xl font-semibold">{loading ? "-" : snapshot?.total_accounts ?? "-"}</p>
        </div>
        <div className={panel}>
          <p className="text-sm text-gray-500">Matched accounts</p>
          <p className="mt-3 text-3xl font-semibold text-green-700">
            {!loading && snapshot ? snapshot.total_accounts - snapshot.mismatched_accounts : "-"}
          </p>
        </div>
        <div className={panel}>
          <p className="text-sm text-gray-500">Mismatched accounts</p>
          <p className={`mt-3 text-3xl font-semibold ${snapshot?.mismatched_accounts ? "text-red-700" : "text-[#202923]"}`}>
            {loading ? "-" : snapshot?.mismatched_accounts ?? "-"}
          </p>
        </div>
      </div>

      {!loading && snapshot && (
        <section className={panel}>
          <div className="flex justify-between gap-3">
            <h3 className="text-lg font-semibold">Discrepancies by currency</h3>
            <p className="text-xs text-gray-500">Snapshot: {new Date(snapshot.snapshot_at).toLocaleString()}</p>
          </div>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {snapshot.currencies.map((row) => (
              <div key={row.currency} className="rounded-lg border border-gray-200 p-4">
                <p className="text-sm font-medium">{row.currency}</p>
                <p className="mt-2 text-2xl font-semibold">{money(row.absolute_discrepancy_cents, row.currency)}</p>
                <p className="mt-1 text-xs text-gray-500">Total absolute discrepancy</p>
                <p className="mt-3 text-sm">Net cache minus ledger: {money(row.net_discrepancy_cents, row.currency)}</p>
              </div>
            ))}
            {snapshot.currencies.length === 0 && <p className="text-sm text-gray-500">No sandbox accounts found.</p>}
          </div>
        </section>
      )}

      <section className={panel}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-lg font-semibold">Account balances</h3>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={mismatches} onChange={(e) => {
              setLoading(true);
              setMismatches(e.target.checked);
              setOffset(0);
            }} />
            Show mismatches only
          </label>
        </div>
        <p className="mt-2 text-sm text-gray-500">Signed differences are cached balance minus posted ledger balance. System clearing accounts are included.</p>
        {loading ? (
          <p className="py-10 text-center text-gray-500">Checking balances...</p>
        ) : snapshot?.items.length ? (
          <div className="mt-5 overflow-x-auto">
            <table className="w-full min-w-[750px] text-left text-sm">
              <thead className="border-b border-gray-200 text-xs text-gray-500">
                <tr>
                  <th className="py-3">Account</th><th>Status</th><th className="text-right">Ledger</th>
                  <th className="text-right">Cached</th><th className="text-right">Difference</th><th className="pl-4">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {snapshot.items.map((row) => (
                  <tr key={row.account_id}>
                    <td className="py-4 pr-4">
                      <p className="font-medium">{row.kind === "clearing" ? "System clearing" : row.email ?? "Customer account"}</p>
                      <p className="mt-1 text-xs text-gray-500 break-all">{row.currency} / {row.account_id}</p>
                    </td>
                    <td className="capitalize">{row.status.replace(/_/g, " ")}</td>
                    <td className="text-right">{money(row.ledger_cents, row.currency)}</td>
                    <td className="text-right">{money(row.cached_cents, row.currency)}</td>
                    <td className={`text-right font-medium ${row.delta_cents ? "text-red-700" : "text-gray-600"}`}>{money(row.delta_cents, row.currency)}</td>
                    <td className="pl-4">
                      <span className={`rounded-full px-3 py-1 text-xs ${row.delta_cents ? "bg-red-100 text-red-700" : "bg-green-100 text-green-700"}`}>
                        {row.delta_cents ? "Mismatch" : "Matched"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="py-10 text-center text-gray-500">{error ? "Unable to check balances." : mismatches ? "No balance mismatches found." : "No accounts found."}</p>
        )}
        {!loading && snapshot && (
          <div className="mt-5 flex items-center justify-between gap-3 text-sm text-gray-500">
            <p>{snapshot.total} matching accounts</p>
            <div className="flex gap-2">
              <button className={button} disabled={offset === 0} onClick={() => { setLoading(true); setOffset((v) => Math.max(0, v - PAGE)); }}>Previous</button>
              <button className={button} disabled={offset + PAGE >= snapshot.total} onClick={() => { setLoading(true); setOffset((v) => v + PAGE); }}>Next</button>
            </div>
          </div>
        )}
      </section>

      <section className={panel}>
        <h3 className="text-lg font-semibold">Persisted reconciliation records</h3>
        <p className="mt-2 text-sm text-gray-500">Database-backed records, if available. These are separate from the process-local settlement comparisons above.</p>
        {runError && <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{runError}</p>}
        {runsLoading ? (
          <p className="py-8 text-center text-gray-500">Loading engine runs...</p>
        ) : runs?.items.length ? (
          <div className="mt-5 space-y-3">
            {runs.items.map((run) => (
              <details key={run.id} className="rounded-lg border border-gray-200 p-4">
                <summary className="cursor-pointer">
                  <div className="inline-flex flex-wrap gap-x-5 gap-y-2 text-sm">
                    <span className="font-medium capitalize">{run.status.replace(/_/g, " ")}</span>
                    <span>{new Date(run.created_at).toLocaleString()}</span>
                    <span>{run.checked_accounts} checked</span>
                    <span>{run.mismatched_accounts} mismatched</span>
                    <span>Reported discrepancy: {run.discrepancy_cents.toLocaleString()} cents</span>
                  </div>
                </summary>
                <p className="mt-4 text-xs text-gray-500 break-all">Run ID: {run.id}</p>
                <pre className="mt-3 max-h-80 overflow-auto rounded-lg bg-gray-50 p-4 text-xs whitespace-pre-wrap break-all">{JSON.stringify(run.report, null, 2)}</pre>
              </details>
            ))}
          </div>
        ) : <p className="py-8 text-center text-gray-500">{runError ? "Unable to load engine history." : "No persisted reconciliation runs found."}</p>}
        {!runsLoading && runs && (
          <div className="mt-5 flex items-center justify-between text-sm text-gray-500">
            <p>{runs.total} engine runs</p>
            <div className="flex gap-2">
              <button className={button} disabled={runOffset === 0} onClick={() => { setRunsLoading(true); setRunOffset((v) => Math.max(0, v - RUN_PAGE)); }}>Previous</button>
              <button className={button} disabled={runOffset + RUN_PAGE >= runs.total} onClick={() => { setRunsLoading(true); setRunOffset((v) => v + RUN_PAGE); }}>Next</button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
