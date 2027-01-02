"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, apiRequest, formatCAD, riskReasonMessage } from "./api";
import type { Account } from "./api";

type Scenario = "deposit" | "transfer" | "burst" | "duplicate" | "over_limit" | "blocked_transfer";

type Payload = {
  destination_account_id: string;
  source_account_id?: string;
  amount_cents: number;
  currency: "CAD";
  idempotency_key: string;
};

type Job = { path: string; body: Payload };

type Result = {
  request: number;
  key: string;
  outcome: string;
  transaction_id: string | null;
  elapsed_ms: number;
  detail: string;
};

type Plan = { jobs: Job[]; next: number };

const scenarios: { id: Scenario; name: string; description: string }[] = [
  { id: "deposit", name: "Normal deposit", description: "Submit a simulated $1 deposit through the transaction API." },
  { id: "transfer", name: "Normal transfer", description: "Move $1 between two of your sandbox accounts if policy and balance allow it." },
  { id: "burst", name: "Velocity review", description: "Submit four separate $1 deposits in sequence. Default risk rules may hold a later request." },
  { id: "duplicate", name: "Duplicate request", description: "Send the exact same $1 deposit twice with the same idempotency key." },
  { id: "over_limit", name: "Amount limit", description: "Send a deposit one cent above the selected account's current per-transaction cap." },
  { id: "blocked_transfer", name: "Restricted transfer", description: "Try a $1 transfer from an account that currently has transfers blocked." },
];

const control = "mt-2 w-full rounded-lg border border-gray-300 bg-white p-3 text-sm disabled:opacity-50";
const panel = "rounded-xl border border-gray-200 bg-white p-6";

export default function SandboxPanel({
  token,
  accounts,
  loadingAccounts,
  onRefresh,
}: {
  token: string;
  accounts: Account[];
  loadingAccounts: boolean;
  onRefresh: () => void;
}) {
  const [scenario, setScenario] = useState<Scenario>("deposit");
  const [source, setSource] = useState("");
  const [destination, setDestination] = useState("");
  const [busy, setBusy] = useState(false);
  const [paused, setPaused] = useState(false);
  const [results, setResults] = useState<Result[]>([]);
  const [error, setError] = useState("");
  const plan = useRef<Plan | null>(null);
  const executing = useRef(false);
  const alive = useRef(true);
  const controller = useRef<AbortController | null>(null);

  // stop sending the next requests if the user leaves this screen
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
    };
  }, []);

  const cadAccounts = accounts.filter((account) => account.currency === "CAD");
  const transfer = scenario === "transfer" || scenario === "blocked_transfer";
  const sourceAccount = cadAccounts.find((account) => account.id === source);
  const destinationAccount = cadAccounts.find((account) => account.id === destination);
  const cap = destinationAccount?.permissions?.max_deposit_cents;

  // build requests for owned sandbox accounts only
  function createJobs(): Job[] | null {
    if (!destinationAccount) {
      setError("Select a destination account.");
      return null;
    }
    if (transfer && (!sourceAccount || sourceAccount.id === destinationAccount.id)) {
      setError("Choose two different sandbox accounts.");
      return null;
    }
    if (scenario === "blocked_transfer" && sourceAccount?.permissions?.allow_transfer !== false) {
      setError("Choose a source account whose transfers are blocked.");
      return null;
    }
    if (scenario === "over_limit" && (cap == null || !Number.isSafeInteger(cap + 1) || cap < 0)) {
      setError("The selected account does not have an available deposit cap.");
      return null;
    }

    const amount = scenario === "over_limit" && cap != null ? cap + 1 : 100;
    const path = transfer ? "/transactions/transfer" : "/transactions/deposit";
    const job = (): Job => ({
      path,
      body: {
        destination_account_id: destinationAccount.id,
        ...(transfer ? { source_account_id: sourceAccount!.id } : {}),
        amount_cents: amount,
        currency: "CAD",
        idempotency_key: crypto.randomUUID(),
      },
    });

    if (scenario === "burst") return Array.from({ length: 4 }, () => job());
    if (scenario === "duplicate") {
      const first = job();
      return [first, first];
    }
    return [job()];
  }

  async function execute() {
    const current = plan.current;
    if (!current || executing.current) return;
    executing.current = true;
    setBusy(true);
    setPaused(false);
    setError("");

    const abort = new AbortController();
    controller.current = abort;

    try {
      while (current.next < current.jobs.length && alive.current && !abort.signal.aborted) {
        const job = current.jobs[current.next];
        const started = performance.now();
        const number = current.next + 1;

        try {
          const response = await apiRequest<{ id: string; status: string }>(
            job.path, token, {
              method: "POST",
              body: JSON.stringify(job.body),
              signal: abort.signal,
            }
          );
          if (!alive.current || abort.signal.aborted) break;
          if (typeof response.id !== "string" || typeof response.status !== "string") {
            throw new Error("Unexpected transaction response.");
          }

          setResults((old) => [...old, {
            request: number,
            key: job.body.idempotency_key,
            outcome: response.status,
            transaction_id: response.id,
            elapsed_ms: Math.round(performance.now() - started),
            detail: response.status === "under_review" ? "Held; funds not posted." : response.status === "posted" ? "Posted or replayed." : "Transaction returned by backend.",
          }]);
          current.next += 1;
        } catch (err) {
          if (!alive.current || abort.signal.aborted) break;
          const known = err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 408;
          const detail = err instanceof ApiError
            ? riskReasonMessage(err.detail) ?? err.message
            : err instanceof Error ? err.message : "Request failed.";

          setResults((old) => [...old, {
            request: number,
            key: job.body.idempotency_key,
            outcome: known && err instanceof ApiError ? `HTTP ${err.status}` : "Outcome unknown",
            transaction_id: null,
            elapsed_ms: Math.round(performance.now() - started),
            detail,
          }]);

          if (!known) {
            // retry the exact same body and key: the first attempt may have posted
            setPaused(true);
            setError("Request outcome is unknown. Check history, then retry this exact request using the same key.");
            break;
          }
          current.next += 1;
          if (err instanceof ApiError && (err.status === 401 || err.status === 429)) {
            setError("The run stopped because the session or request limit requires attention.");
            plan.current = null;
            break;
          }
        }
      }
      if (current.next >= current.jobs.length) plan.current = null;
    } finally {
      executing.current = false;
      if (alive.current) {
        setBusy(false);
        onRefresh();
      }
    }
  }

  function start() {
    if (busy || paused || loadingAccounts || executing.current) return;
    setError("");
    const jobs = createJobs();
    if (!jobs) return;
    if (!window.confirm(`Run ${jobs.length} simulated request(s)? Posted transactions will update your sandbox balances.`)) return;
    setResults([]);
    plan.current = { jobs, next: 0 };
    void execute();
  }

  function discard() {
    if (!window.confirm("Stop the remaining requests? An earlier request may have posted. Check Transaction history before starting another simulation.")) return;
    plan.current = null;
    setPaused(false);
    setError("");
  }

  const duplicateIds = results.filter((row) => row.transaction_id).map((row) => row.transaction_id);
  const duplicateConfirmed = scenario === "duplicate" && results.length === 2 && duplicateIds.length === 2 && duplicateIds[0] === duplicateIds[1];

  return (
    <div className="space-y-6">
      <section className={panel}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-xl font-semibold">Transaction simulator</h3>
          <button className="rounded-lg border border-gray-300 px-4 py-2 text-sm disabled:opacity-50"
            disabled={busy || loadingAccounts} onClick={onRefresh}>Refresh accounts</button>
        </div>
        <p className="mt-2 text-sm text-gray-500">
          Test the actual backend with simulated CAD transactions. Successful requests change your sandbox balances;
          held or rejected requests remain subject to the normal risk rules.
        </p>

        <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {scenarios.map((item) => (
            <button key={item.id} disabled={busy || paused}
              onClick={() => { setScenario(item.id); setResults([]); setError(""); }}
              className={`rounded-xl border p-4 text-left disabled:opacity-60 ${scenario === item.id ? "border-[#204a39] bg-[#f1f7f3]" : "border-gray-200 bg-white"}`}>
              <p className="font-medium">{item.name}</p>
              <p className="mt-2 text-xs text-gray-600">{item.description}</p>
            </button>
          ))}
        </div>

        {cadAccounts.length === 0 && !loadingAccounts ? (
          <p className="mt-6 rounded-lg bg-amber-50 p-4 text-sm text-amber-800">Create a CAD sandbox account in Accounts first.</p>
        ) : (
          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            {transfer && (
              <label className="text-sm font-medium">
                Source account
                <select className={control} disabled={busy || paused || loadingAccounts} value={source} onChange={(e) => setSource(e.target.value)}>
                  <option value="">Select source</option>
                  {cadAccounts.map((account) => (
                    <option key={account.id} value={account.id}>{account.id.slice(0, 8)} / {account.status.replace(/_/g, " ")} / {formatCAD(account.balance_cents)}</option>
                  ))}
                </select>
              </label>
            )}
            <label className="text-sm font-medium">
              Deposit into / destination account
              <select className={control} disabled={busy || paused || loadingAccounts} value={destination} onChange={(e) => setDestination(e.target.value)}>
                <option value="">Select destination</option>
                {cadAccounts.filter((account) => !transfer || account.id !== source).map((account) => (
                  <option key={account.id} value={account.id}>{account.id.slice(0, 8)} / {account.status.replace(/_/g, " ")} / {formatCAD(account.balance_cents)}</option>
                ))}
              </select>
            </label>
          </div>
        )}

        {scenario === "over_limit" && cap != null && (
          <p className="mt-4 text-sm text-gray-600">Current cap: {formatCAD(cap)}. Test amount: {formatCAD(cap + 1)}.</p>
        )}
        {scenario === "blocked_transfer" && (
          <p className="mt-4 text-sm text-gray-600">Use an unverified or frozen source account. The backend decides whether the request is allowed.</p>
        )}
        {error && <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}

        <div className="mt-5 flex flex-wrap gap-3">
          {paused ? (
            <>
              <button onClick={() => void execute()} disabled={busy || loadingAccounts} className="rounded-lg bg-[#204a39] px-5 py-3 text-sm text-white disabled:opacity-50">Retry same request</button>
              <button onClick={discard} disabled={busy} className="rounded-lg border border-gray-300 px-5 py-3 text-sm disabled:opacity-50">Stop simulation</button>
            </>
          ) : (
            <button onClick={start} disabled={busy || loadingAccounts || !cadAccounts.length}
              className="rounded-lg bg-[#204a39] px-5 py-3 text-sm font-medium text-white disabled:opacity-50">
              {busy ? "Running simulation..." : "Run scenario"}
            </button>
          )}
        </div>
      </section>

      <section className={panel}>
        <h3 className="text-lg font-semibold">Request results</h3>
        <p className="mt-1 text-sm text-gray-500">Actual server outcomes and client-observed round-trip times. Check transaction history for posted balances.</p>
        {results.length ? (
          <div className="mt-5 overflow-x-auto">
            <table className="w-full min-w-[600px] text-left text-sm">
              <thead className="border-b border-gray-200 text-xs text-gray-500">
                <tr><th className="py-3">Request</th><th>Outcome</th><th>Transaction / reason</th><th className="text-right">Latency</th></tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {results.map((row, index) => (
                  <tr key={index}>
                    <td className="py-4 pr-3">
                      <p>{row.request}</p>
                      <p className="mt-1 text-xs text-gray-500">Key: {row.key.slice(0, 8)}</p>
                    </td>
                    <td className="pr-3">
                      <span className={`rounded-full px-3 py-1 text-xs capitalize ${row.outcome === "posted" ? "bg-green-100 text-green-700" : row.outcome === "under_review" ? "bg-amber-100 text-amber-800" : "bg-gray-100 text-gray-800"}`}>
                        {row.outcome.replace(/_/g, " ")}
                      </span>
                    </td>
                    <td className="pr-3">
                      <p className="text-xs break-all text-gray-500">{row.transaction_id}</p>
                      <p className="mt-1">{row.detail}</p>
                    </td>
                    <td className="text-right">{row.elapsed_ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="py-10 text-center text-gray-500">Run a scenario to see its results.</p>}
        {duplicateConfirmed && <p className="mt-4 rounded-lg bg-green-50 p-4 text-sm text-green-800">Both requests returned the same transaction ID. Verify the balance/history to confirm only one posting.</p>}
      </section>
    </div>
  );
}
