"use client";

import { useEffect, useRef, useState } from "react";
import { apiRequest } from "./api";

export type Mismatch = {
  mismatch_id?: string;
  run_id?: string;
  transaction_id: string;
  external_ref_id: string | null;
  mismatch_type: string;
  status: string;
  expected_amount_cents: number | null;
  actual_amount_cents: number | null;
  diff_cents: number | null;
  expected_currency: string | null;
  actual_currency: string | null;
  expected_status: string | null;
  actual_status: string | null;
  compensating_entry_id?: string;
};

type Run = {
  run_id: string;
  source: string;
  created_at: string;
  matched_count: number;
  mismatch_count: number;
  net_diff_cents: number;
  total_internal_cents: number;
  total_external_cents: number;
};

type Compensation = {
  created: boolean;
  compensating_entry: { id: string; amount_cents: number; currency: string };
};

export const panel = "rounded-xl border border-gray-200 bg-white p-6";
export const button = "rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm disabled:opacity-50";
export const primary = "rounded-lg bg-[#204a39] px-4 py-2 text-sm text-white disabled:opacity-50";
export const control = "rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm disabled:opacity-50";
const PAGE = 25;
const kinds = ["amount_mismatch", "status_mismatch", "currency_mismatch", "duplicate_settlement", "missing_external", "missing_internal"];

export function human(value: string) { return value.replace(/_/g, " "); }
export function amount(cents: number | null, currency: string | null) {
  if (cents === null) return "—";
  return currency ? `${currency} ${(cents / 100).toLocaleString("en-CA", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : `${cents.toLocaleString()} cents`;
}
export function errorText(err: unknown) {
  return err instanceof Error ? err.message : "Unable to complete the request.";
}

export function MismatchTable({
  items, onInspect,
}: {
  items: Mismatch[];
  onInspect?: (item: Mismatch) => void;
}) {
  if (!items.length) return <p className="py-8 text-center text-sm text-gray-500">No matching discrepancies.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[780px] text-left text-sm">
        <thead className="border-b border-gray-200 text-xs text-gray-500">
          <tr><th className="py-3">Transaction</th><th>Mismatch</th><th>Internal</th><th>External</th><th>Difference</th><th>Status</th>{onInspect && <th/>}</tr>
        </thead>
        <tbody className="divide-y divide-gray-200">
          {items.map((item, i) => (
            <tr key={item.mismatch_id ?? `${item.transaction_id}-${i}`}>
              <td className="py-4 pr-3">
                <p className="font-mono text-xs break-all max-w-[220px]">{item.transaction_id}</p>
                {item.external_ref_id && <p className="mt-1 text-xs text-gray-500 break-all max-w-[220px]">{item.external_ref_id}</p>}
              </td>
              <td className="pr-3 capitalize font-medium">{human(item.mismatch_type)}</td>
              <td className="pr-3">{amount(item.expected_amount_cents, item.expected_currency)}<p className="text-xs text-gray-500 capitalize">{human(item.expected_status ?? "missing")}</p></td>
              <td className="pr-3">{amount(item.actual_amount_cents, item.actual_currency)}<p className="text-xs text-gray-500 capitalize">{human(item.actual_status ?? "missing")}</p></td>
              <td className="pr-3">{item.expected_currency === item.actual_currency ? amount(item.diff_cents, item.actual_currency) : "Not comparable"}</td>
              <td><span className={`rounded-full px-2.5 py-1 text-xs capitalize ${item.status === "resolved" ? "bg-green-100 text-green-700" : "bg-amber-100 text-amber-800"}`}>{human(item.status)}</span></td>
              {onInspect && <td className="pl-3 text-right"><button className={button} onClick={() => onInspect(item)}>Inspect</button></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function SettlementReconciliation({ token }: { token: string }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [selected, setSelected] = useState("");
  const [items, setItems] = useState<Mismatch[]>([]);
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [rowsLoading, setRowsLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [rowsError, setRowsError] = useState("");
  const [message, setMessage] = useState("");
  const [inspection, setInspection] = useState<Mismatch | null>(null);
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const lock = useRef(false);

  // Refresh the session history, selecting the newest available run if needed.
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Run[]>("/reconciliation/runs?limit=100", token, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        setRuns(data);
        setSelected((old) => data.some((run) => run.run_id === old) ? old : data[0]?.run_id ?? "");
        setError("");
      })
      .catch((err) => { if (!controller.signal.aborted) setError(errorText(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, refresh]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ run_id: selected, limit: String(PAGE + 1), offset: String(offset) });
    if (status) params.set("status", status);
    if (kind) params.set("mismatch_type", kind);
    apiRequest<Mismatch[]>(`/reconciliation/mismatches?${params}`, token, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) { setItems(data); setRowsError(""); } })
      .catch((err) => { if (!controller.signal.aborted) { setItems([]); setRowsError(errorText(err)); } })
      .finally(() => { if (!controller.signal.aborted) setRowsLoading(false); });
    return () => controller.abort();
  }, [token, selected, offset, status, kind, refresh]);

  function resetSelection() {
    setInspection(null);
    setReason("");
    setConfirmed(false);
    setOffset(0);
    setItems([]);
    setRowsLoading(true);
  }

  async function run(mode: "database" | "demo") {
    if (lock.current) return;
    lock.current = true;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiRequest<Run>(`/reconciliation/run?mode=${mode}`, token, { method: "POST" });
      setRuns((old) => [result, ...old].slice(0, 100));
      resetSelection();
      setStatus(""); setKind("");
      setSelected(result.run_id);
      setRefresh((old) => old + 1);
      setMessage(`Comparison completed: ${result.matched_count} matched, ${result.mismatch_count} mismatched.`);
    } catch (err) { setError(errorText(err)); }
    finally { lock.current = false; setBusy(false); }
  }

  const eligible = inspection?.status === "open" && inspection.mismatch_type === "amount_mismatch"
    && Boolean(inspection.expected_currency) && inspection.expected_currency === inspection.actual_currency
    && inspection.diff_cents !== null && inspection.diff_cents !== 0;

  async function compensate() {
    if (!inspection?.mismatch_id || !eligible || !confirmed || !reason.trim() || lock.current) return;
    lock.current = true;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiRequest<Compensation>(
        `/reconciliation/mismatches/${inspection.mismatch_id}/compensate`, token,
        { method: "POST", body: JSON.stringify({ reason: reason.trim() }) }
      );
      setMessage(`${result.created ? "Created" : "Reused"} simulated adjustment: ${amount(result.compensating_entry.amount_cents, result.compensating_entry.currency)}. No account balance changed.`);
      resetSelection();
      setRefresh((old) => old + 1);
    } catch (err) {
      setError(errorText(err) + " Refresh the run before retrying if the result is uncertain.");
    } finally { lock.current = false; setBusy(false); }
  }

  const current = runs.find((run) => run.run_id === selected);

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Settlement reconciliation</h2>
          <p className="mt-1 text-sm text-gray-500">Compare internal transactions with external settlement records.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className={button} disabled={busy || loading} onClick={() => { setLoading(true); resetSelection(); setRefresh((v) => v + 1); }}>Refresh history</button>
          <button className={button} disabled={busy || loading} onClick={() => run("demo")}>Run sample comparison</button>
          <button className={primary} disabled={busy || loading} onClick={() => run("database")}>{busy ? "Processing..." : "Compare database to CSV"}</button>
        </div>
      </header>
      <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
        Session only: comparisons, adjustments and their audit events reset on backend restart. Adjustments are simulated records, not posted ledger entries. The shipped CSV may use synthetic IDs unrelated to your local database.
      </p>
      {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {message && <p role="status" className="rounded-lg bg-green-50 p-3 text-sm text-green-700">{message}</p>}
      <section className={panel}>
        <label className="flex flex-col gap-2 text-sm font-medium">
          Recent comparison runs (up to 100)
          <select className={control} disabled={busy || loading || !runs.length} value={selected} onChange={(e) => { resetSelection(); setSelected(e.target.value); }}>
            {!runs.length && <option value="">No comparison runs yet</option>}
            {runs.map((row) => <option key={row.run_id} value={row.run_id}>{new Date(row.created_at).toLocaleString()} · {human(row.source)} · {row.mismatch_count} mismatches · {row.run_id.slice(0, 8)}</option>)}
          </select>
        </label>
        {current && (
          <div className="mt-4 grid gap-3 sm:grid-cols-3">
            {[
              ["Matched records", current.matched_count.toLocaleString()],
              ["Original mismatches", current.mismatch_count.toLocaleString()],
              ["Raw net difference (cents)", current.net_diff_cents.toLocaleString()],
            ].map(([label, value]) => <div key={label} className="rounded-lg border border-gray-200 p-4"><p className="text-sm text-gray-500">{label}</p><p className="mt-2 text-2xl font-semibold">{value}</p></div>)}
          </div>
        )}
        {current && <p className="mt-3 text-xs text-gray-500">Net difference is external minus internal, across records; mixed currencies are not converted. Counts reflect the original comparison.</p>}
      </section>
      {current && (
        <section className={panel}>
          <div className="flex flex-wrap justify-between items-center gap-3">
            <h3 className="text-lg font-semibold">Settlement mismatches</h3>
            <div className="flex flex-wrap gap-2">
              <select aria-label="Mismatch status" className={control} disabled={busy} value={status} onChange={(e) => { resetSelection(); setStatus(e.target.value); }}><option value="">All statuses</option><option value="open">Open</option><option value="resolved">Resolved</option></select>
              <select aria-label="Mismatch type" className={control} disabled={busy} value={kind} onChange={(e) => { resetSelection(); setKind(e.target.value); }}><option value="">All types</option>{kinds.map((value) => <option key={value} value={value}>{human(value)}</option>)}</select>
            </div>
          </div>
          {rowsError && <p role="alert" className="mt-3 text-sm text-red-700">{rowsError}</p>}
          {rowsLoading ? <p className="py-8 text-center text-gray-500">Loading mismatches...</p> : <MismatchTable items={items.slice(0, PAGE)} onInspect={(item) => { if (!busy) { setInspection(item); setReason(""); setConfirmed(false); } }} />}
          <div className="mt-4 flex justify-end gap-2">
            <button className={button} disabled={offset === 0 || rowsLoading || busy} onClick={() => { setInspection(null); setRowsLoading(true); setOffset((v) => Math.max(0, v - PAGE)); }}>Previous</button>
            <button className={button} disabled={items.length <= PAGE || rowsLoading || busy} onClick={() => { setInspection(null); setRowsLoading(true); setOffset((v) => v + PAGE); }}>Next</button>
          </div>
        </section>
      )}
      {inspection && (
        <section className={panel}>
          <div className="flex justify-between gap-3">
            <h3 className="text-lg font-semibold capitalize">{human(inspection.mismatch_type)}</h3>
            <button className={button} disabled={busy} onClick={() => setInspection(null)}>Close</button>
          </div>
          <p className="mt-2 text-xs text-gray-500 break-all">Mismatch ID: {inspection.mismatch_id}</p>
          <MismatchTable items={[inspection]} />
          {inspection.compensating_entry_id && <p className="mt-3 text-sm break-all">Adjustment ID: {inspection.compensating_entry_id}</p>}
          {eligible ? (
            <div className="mt-4 space-y-3 border-t border-gray-200 pt-4">
              <p className="text-sm text-gray-600">Proposed simulated adjustment: <strong>{amount(inspection.diff_cents, inspection.actual_currency)}</strong></p>
              <label className="block text-sm font-medium">Reason<textarea className={`${control} mt-2 w-full`} disabled={busy} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} rows={3} /></label>
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={busy} checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> I confirm this creates a session-only adjustment, not a ledger posting.</label>
              <button className={primary} disabled={busy || !confirmed || !reason.trim()} onClick={compensate}>Create compensating entry</button>
            </div>
          ) : <p className="mt-4 rounded-lg bg-gray-50 p-3 text-sm text-gray-600">{inspection.status === "resolved" ? "This mismatch has been resolved in this session." : "Manual review required. Only open amount mismatches with matching currencies can be compensated."}</p>}
        </section>
      )}
    </div>
  );
}
