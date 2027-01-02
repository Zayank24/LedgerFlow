"use client";

import { useEffect, useRef, useState } from "react";
import { apiRequest } from "./api";
import { MismatchTable, human, panel, control, primary, button, errorText } from "./SettlementReconciliation";
import type { Mismatch } from "./SettlementReconciliation";

type Scenario = { name: string; description: string; expected_mismatch_type: string };
type ScenarioResult = {
  scenario: Scenario;
  reconciliation: {
    matched_count: number;
    mismatch_count: number;
    net_diff_cents: number;
    mismatches: Mismatch[];
  };
  audit_event: { action: string; actor: string; timestamp: string; mismatch_count: number };
};

export default function ReconciliationSandbox({ token }: { token: string }) {
  const [catalog, setCatalog] = useState<Scenario[]>([]);
  const [choice, setChoice] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ScenarioResult | null>(null);
  const [elapsed, setElapsed] = useState<number | null>(null);
  const lock = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Scenario[]>("/sandbox/scenarios", token, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        setCatalog(data);
        setChoice((old) => data.some((row) => row.name === old) ? old : data[0]?.name ?? "");
        setError("");
      })
      .catch((err) => { if (!controller.signal.aborted) setError(errorText(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, refresh]);

  async function execute() {
    if (!choice || lock.current) return;
    lock.current = true;
    setBusy(true); setError(""); setResult(null); setElapsed(null);
    const start = performance.now();
    try {
      const response = await apiRequest<ScenarioResult>(
        `/sandbox/scenarios/${encodeURIComponent(choice)}`, token, { method: "POST" }
      );
      setResult(response);
      setElapsed(performance.now() - start);
    } catch (err) { setError(errorText(err)); }
    finally { lock.current = false; setBusy(false); }
  }

  const selected = catalog.find((row) => row.name === choice);
  const caught = result ? result.reconciliation.mismatches.some((row) => row.mismatch_type === result.scenario.expected_mismatch_type) : false;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Reconciliation sandbox</h2>
          <p className="mt-1 text-sm text-gray-500">Inject an isolated external settlement failure and inspect the engine response.</p>
        </div>
        <button className={button} disabled={busy || loading} onClick={() => { setLoading(true); setRefresh((v) => v + 1); }}>Refresh scenarios</button>
      </header>
      <p className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">Scenarios use a copied synthetic baseline. No customer transactions, external CSV or ledger balances are modified. Audit events are session-only.</p>
      <section className={panel}>
        <label className="block text-sm font-medium">
          Failure scenario
          <select className={`${control} mt-2 block w-full max-w-xl`} value={choice} disabled={busy || loading} onChange={(e) => { setChoice(e.target.value); setResult(null); setElapsed(null); }}>
            {!catalog.length && <option value="">No scenarios available</option>}
            {catalog.map((item) => <option key={item.name} value={item.name}>{human(item.name)}</option>)}
          </select>
        </label>
        {selected && <div className="mt-4 space-y-2 text-sm"><p>{selected.description}</p><p className="text-gray-500">Expected detection: <span className="capitalize font-medium text-gray-700">{human(selected.expected_mismatch_type)}</span></p></div>}
        <button className={`${primary} mt-5`} disabled={busy || loading || !choice} onClick={execute}>{busy ? "Running scenario..." : "Execute scenario"}</button>
        {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
      </section>
      {result && (
        <>
          <section className={panel}>
            <div className="flex flex-wrap justify-between items-center gap-3">
              <h3 className="text-lg font-semibold capitalize">{human(result.scenario.name)} results</h3>
              <span className={`rounded-full px-3 py-1 text-sm ${caught ? "bg-green-100 text-green-700" : "bg-red-100 text-red-700"}`}>{caught ? "Expected mismatch detected" : "Expected mismatch not detected"}</span>
            </div>
            <div className="mt-4 grid gap-4 sm:grid-cols-3">
              <div className="rounded-lg border border-gray-200 p-4"><p className="text-sm text-gray-500">Matched</p><p className="mt-2 text-2xl font-semibold">{result.reconciliation.matched_count}</p></div>
              <div className="rounded-lg border border-gray-200 p-4"><p className="text-sm text-gray-500">Mismatches</p><p className="mt-2 text-2xl font-semibold">{result.reconciliation.mismatch_count}</p></div>
              <div className="rounded-lg border border-gray-200 p-4"><p className="text-sm text-gray-500">Browser round-trip</p><p className="mt-2 text-2xl font-semibold">{elapsed?.toFixed(0)} ms</p></div>
            </div>
            <div className="mt-5"><MismatchTable items={result.reconciliation.mismatches} /></div>
          </section>
          <section className={panel}>
            <h3 className="text-lg font-semibold">Scenario audit event</h3>
            <dl className="mt-4 space-y-2 text-sm">
              <div><dt className="text-gray-500">Action</dt><dd>{result.audit_event.action}</dd></div>
              <div><dt className="text-gray-500">Actor</dt><dd>{result.audit_event.actor}</dd></div>
              <div><dt className="text-gray-500">Time</dt><dd>{new Date(result.audit_event.timestamp).toLocaleString()}</dd></div>
            </dl>
            <p className="mt-4 text-sm text-gray-500">Find this event in Audit logs → Engine session.</p>
          </section>
        </>
      )}
    </div>
  );
}
