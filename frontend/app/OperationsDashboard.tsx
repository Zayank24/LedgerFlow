"use client";

import { useEffect, useState } from "react";
import { apiRequest, ApiError, formatCAD, riskReasonMessage } from "./api";

type CaseStatus = "pending" | "approved" | "rejected" | "auto_rejected";
type Case = {
  transaction_id: string;
  review_id: string | null;
  tx_type: string;
  transaction_status: string;
  case_status: CaseStatus;
  amount_cents: number;
  currency: string;
  risk_score: number;
  reason_code: string | null;
  reason_message: string | null;
  model_version: string;
  created_at: string;
  resolved_at: string | null;
};

type CaseList = {
  items: Case[];
  total: number;
  counts: Record<CaseStatus, number>;
};

type AccountSnapshot = {
  id: string;
  email: string | null;
  status: string;
  currency: string;
  balance_cents: number;
};

type Prediction = {
  account_id: string;
  account_role: string;
  available: boolean;
  message: string | null;
  model_name: string | null;
  predicted_label: string | null;
  fraud_score: number | null;
  probabilities: Record<string, number> | null;
  features: Record<string, string | number | boolean> | null;
};

type Assessment = {
  decision: string;
  model_version: string;
  risk_score: number;
  reason_code: string | null;
  reason_message: string | null;
  triggered_rules: string[];
  created_at: string;
};

type Entry = {
  account_id: string;
  side: string;
  amount_cents: number;
  created_at: string;
};

type Investigation = Case & {
  source: AccountSnapshot | null;
  destination: AccountSnapshot;
  reviewer_id: string | null;
  decision_notes: string | null;
  assessments: Assessment[];
  entries: Entry[];
  predictions: Prediction[];
};

const labels: Record<CaseStatus, string> = {
  pending: "Under review",
  approved: "Approved",
  rejected: "Rejected",
  auto_rejected: "Auto-rejected",
};

const pageSize = 50;

function StatusBadge({ status }: { status: CaseStatus }) {
  const color =
    status === "pending"
      ? "bg-amber-100 text-amber-800"
      : status === "approved"
      ? "bg-green-100 text-green-700"
      : "bg-red-100 text-red-700";

  return (
    <span className={`inline-flex whitespace-nowrap rounded-full px-3 py-1 text-xs font-medium ${color}`}>
      {labels[status] ?? status}
    </span>
  );
}

function displayError(err: unknown) {
  if (err instanceof ApiError) {
    return riskReasonMessage(err.detail) ?? err.message;
  }
  return err instanceof Error ? err.message : "Unable to complete the request.";
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`;
}

function formatAmount(cents: number, currency: string) {
  return currency === "CAD"
    ? formatCAD(cents)
    : new Intl.NumberFormat("en-CA", { style: "currency", currency }).format(cents / 100);
}

function AccountDetails({
  title,
  account,
}: {
  title: string;
  account: AccountSnapshot | null;
}) {
  return (
    <div className="rounded-xl border border-gray-200 p-4">
      <p className="text-sm font-medium text-gray-500">{title}</p>
      {account ? (
        <>
          <p className="mt-2 font-medium break-all">{account.email ?? "Unknown owner"}</p>
          <p className="mt-1 text-sm capitalize">{account.status.replace(/_/g, " ")}</p>
          <p className="mt-3 text-xl font-semibold">
            {formatAmount(account.balance_cents, account.currency)}
          </p>
          <p className="text-xs text-gray-500">Current cached ledger balance</p>
          <p className="mt-3 break-all text-xs text-gray-500">{account.id}</p>
        </>
      ) : (
        <p className="mt-2 text-sm text-gray-500">Sandbox clearing account</p>
      )}
    </div>
  );
}

export default function OperationsDashboard({ token }: { token: string }) {
  const [cases, setCases] = useState<CaseList | null>(null);
  const [status, setStatus] = useState("all");
  const [txType, setTxType] = useState("all");
  const [sort, setSort] = useState("newest");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [selected, setSelected] = useState<string | null>(null);
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  // fetch a filtered page and get the actual queue totals from the backend
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({
      status, tx_type: txType, sort, q: search,
      offset: String(offset), limit: String(pageSize),
    });

    apiRequest<CaseList>(
      `/admin/operations/cases?${params}`,
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setCases(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setCases(null);
          setError(displayError(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [token, status, txType, sort, search, offset, refresh]);

  // load one investigation when an admin opens a case
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();

    apiRequest<Investigation>(
      `/admin/operations/cases/${selected}`,
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setInvestigation(data);
          setDetailError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setInvestigation(null);
          setDetailError(displayError(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });

    return () => controller.abort();
  }, [token, selected, refresh]);

  function reload() {
    setLoading(true);
    if (selected) setDetailLoading(true);
    setRefresh((value) => value + 1);
  }

  function openCase(id: string) {
    setInvestigation(null);
    setDetailLoading(true);
    setDetailError("");
    setMessage("");
    setNotes("");
    setSelected(id);
  }

  // the backend is responsible for settling the held transaction
  async function decide(decision: "approve" | "reject") {
    if (!investigation?.review_id || investigation.case_status !== "pending" || busy) return;
    const reason = notes.trim();
    if (!reason) {
      setDetailError("Enter a reason for your decision.");
      return;
    }
    if (!window.confirm(
      decision === "approve"
        ? "Approve and post this simulated transaction?"
        : "Reject this simulated transaction without posting funds?"
    )) return;

    setBusy(true);
    setDetailError("");
    setMessage("");

    try {
      await apiRequest(
        `/admin/operations/reviews/${investigation.review_id}/${decision}`,
        token,
        { method: "POST", body: JSON.stringify({ notes: reason }) }
      );
      setMessage(decision === "approve"
        ? "Transaction approved and posted."
        : "Transaction rejected without posting.");
      setNotes("");
      reload();
    } catch (err) {
      setDetailError(displayError(err));
    } finally {
      setBusy(false);
    }
  }

  const controlStyle = "rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm";
  const buttonStyle = "rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium disabled:opacity-50";

  if (selected) {
    return (
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            disabled={busy}
            onClick={() => {
              setSelected(null);
              setInvestigation(null);
              setMessage("");
            }}
            className={buttonStyle}
          >
            Back to suspicious activity
          </button>
          <button disabled={busy || detailLoading} onClick={reload} className={buttonStyle}>
            Refresh investigation
          </button>
        </div>

        {message && <p role="status" className="rounded-lg bg-green-50 p-4 text-sm text-green-700">{message}</p>}
        {detailError && <p role="alert" className="rounded-lg bg-red-50 p-4 text-sm text-red-700">{detailError}</p>}

        {detailLoading ? (
          <p className="p-8 text-center text-gray-500">Loading investigation...</p>
        ) : investigation ? (
          <>
            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <div className="flex flex-wrap justify-between gap-3">
                <div>
                  <h2 className="text-2xl font-semibold capitalize">{investigation.tx_type} investigation</h2>
                  <p className="mt-1 break-all text-xs text-gray-500">{investigation.transaction_id}</p>
                </div>
                <StatusBadge status={investigation.case_status} />
              </div>
              <div className="mt-6 grid gap-5 sm:grid-cols-3">
                <div>
                  <p className="text-sm text-gray-500">Amount</p>
                  <p className="mt-1 text-2xl font-semibold">{formatAmount(investigation.amount_cents, investigation.currency)}</p>
                </div>
                <div>
                  <p className="text-sm text-gray-500">Original risk score</p>
                  <p className="mt-1 text-2xl font-semibold">{investigation.risk_score.toFixed(2)}</p>
                </div>
                <div>
                  <p className="text-sm text-gray-500">Ledger status</p>
                  <p className="mt-1 text-lg font-medium capitalize">{investigation.transaction_status.replace(/_/g, " ")}</p>
                </div>
              </div>
              <p className="mt-5 rounded-lg bg-gray-50 p-4 text-sm">{investigation.reason_message ?? "Risk assessment recorded."}</p>
              <p className="mt-2 text-xs text-gray-500">{new Date(investigation.created_at).toLocaleString()}</p>
            </section>

            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <h3 className="text-lg font-semibold">Accounts</h3>
              <div className="mt-4 grid gap-4 lg:grid-cols-2">
                <AccountDetails title="Source" account={investigation.source} />
                <AccountDetails title="Destination" account={investigation.destination} />
              </div>
            </section>

            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <h3 className="text-lg font-semibold">Model predictions</h3>
              <p className="mt-2 text-sm text-gray-500">
                Advisory predictions from synthetic, rule-derived training labels.
                Inputs reconstruct prior activity using current account status and policy.
                Not a confirmed probability of fraud.
              </p>
              <div className="mt-5 grid gap-4 lg:grid-cols-2">
                {investigation.predictions.map((prediction) => (
                  <article key={prediction.account_id} className="rounded-lg border border-gray-200 p-4">
                    <p className="font-medium capitalize">{prediction.account_role} account</p>
                    {prediction.available && prediction.fraud_score !== null ? (
                      <>
                        <p className="mt-3 text-xs text-gray-500">Model score (1 - P(allow))</p>
                        <p className="text-2xl font-semibold">{percent(prediction.fraud_score)}</p>
                        <p className="mt-2 text-sm capitalize">Prediction: {prediction.predicted_label?.replace(/_/g, " ")}</p>
                        <p className="mt-1 text-xs text-gray-500">{prediction.model_name}</p>
                        <div className="mt-4 space-y-3">
                          {Object.entries(prediction.probabilities ?? {}).map(([label, probability]) => (
                            <div key={label}>
                              <div className="flex justify-between text-sm">
                                <span className="capitalize">{label.replace(/_/g, " ")}</span>
                                <span>{percent(probability)}</span>
                              </div>
                              <div className="mt-1 h-2 rounded-full bg-gray-100">
                                <div className="h-2 rounded-full bg-[#48765c]" style={{ width: percent(probability) }} />
                              </div>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (
                      <p className="mt-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-800">
                        {prediction.message ?? "Prediction unavailable."}
                      </p>
                    )}
                    <details className="mt-4 text-sm">
                      <summary className="cursor-pointer text-gray-600">Model inputs</summary>
                      <dl className="mt-3 space-y-2">
                        {Object.entries(prediction.features ?? {}).map(([key, value]) => (
                          <div key={key} className="flex justify-between gap-3 text-xs">
                            <dt className="text-gray-500">{key.replace(/_/g, " ")}</dt>
                            <dd className="text-right">{String(value)}</dd>
                          </div>
                        ))}
                      </dl>
                    </details>
                  </article>
                ))}
              </div>
            </section>

            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <h3 className="text-lg font-semibold">Risk assessment history</h3>
              <div className="mt-4 space-y-3">
                {investigation.assessments.map((assessment, index) => (
                  <article key={index} className="rounded-lg border border-gray-200 p-4">
                    <div className="flex flex-wrap justify-between gap-2">
                      <p className="font-medium capitalize">{assessment.decision.replace(/_/g, " ")}</p>
                      <p className="text-xs text-gray-500">{assessment.model_version}</p>
                    </div>
                    <p className="mt-2 text-sm">{assessment.reason_message}</p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {assessment.triggered_rules.map((rule, i) => (
                        <span key={`${rule}-${i}`} className="rounded-full bg-gray-100 px-3 py-1 text-xs text-gray-700">
                          {rule.replace(/_/g, " ")}
                        </span>
                      ))}
                    </div>
                    <p className="mt-2 text-xs text-gray-500">{new Date(assessment.created_at).toLocaleString()}</p>
                  </article>
                ))}
              </div>
            </section>

            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <h3 className="text-lg font-semibold">Ledger entries</h3>
              {investigation.entries.length === 0 ? (
                <p className="mt-3 text-sm text-gray-500">No funds have been posted for this transaction.</p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b text-gray-500">
                      <tr><th className="py-2">Account</th><th>Side</th><th className="text-right">Amount</th></tr>
                    </thead>
                    <tbody className="divide-y">
                      {investigation.entries.map((entry, index) => (
                        <tr key={index}>
                          <td className="py-3 break-all text-xs">{entry.account_id}</td>
                          <td className="capitalize">{entry.side}</td>
                          <td className="text-right">{formatAmount(entry.amount_cents, investigation.currency)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="mt-3 text-right text-sm font-medium">
                    Net ledger amount: {formatAmount(investigation.entries.reduce((sum, entry) => sum + entry.amount_cents, 0), investigation.currency)}
                  </p>
                </div>
              )}
            </section>

            <section className="rounded-xl border border-gray-200 bg-white p-6">
              <h3 className="text-lg font-semibold">Review decision</h3>
              {investigation.case_status === "pending" && investigation.review_id ? (
                <>
                  <p className="mt-2 text-sm text-gray-500">
                    Approval posts the held transaction only if the current account and balance checks pass.
                    Rejection does not post funds.
                  </p>
                  <label className="mt-4 block text-sm font-medium">
                    Investigation notes
                    <textarea
                      disabled={busy}
                      value={notes}
                      maxLength={500}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Record why you are approving or rejecting this transaction..."
                      className="mt-2 w-full rounded-lg border border-gray-300 p-3 text-sm"
                      rows={3}
                    />
                  </label>
                  <div className="mt-4 flex flex-wrap gap-3">
                    <button disabled={busy || !notes.trim()} onClick={() => decide("approve")}
                      className="rounded-lg bg-[#204a39] px-5 py-3 text-sm font-medium text-white disabled:opacity-50">
                      Approve and post
                    </button>
                    <button disabled={busy || !notes.trim()} onClick={() => decide("reject")}
                      className="rounded-lg border border-red-300 px-5 py-3 text-sm font-medium text-red-700 disabled:opacity-50">
                      Reject
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <p className="mt-3 text-sm font-medium">{labels[investigation.case_status]}</p>
                  {investigation.decision_notes && <p className="mt-2 text-sm">{investigation.decision_notes}</p>}
                  {investigation.resolved_at && <p className="mt-2 text-xs text-gray-500">{new Date(investigation.resolved_at).toLocaleString()}</p>}
                  {investigation.reviewer_id && <p className="mt-1 text-xs text-gray-500 break-all">Reviewer: {investigation.reviewer_id}</p>}
                  {investigation.case_status === "auto_rejected" && <p className="mt-2 text-sm text-gray-500">Rejected by the risk engine. There is no pending review to resolve.</p>}
                </>
              )}
            </section>
          </>
        ) : null}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold">Risk operations</h2>
          <p className="mt-1 text-sm text-gray-500">Review flagged sandbox transactions and investigate risk decisions.</p>
        </div>
        <button onClick={reload} disabled={loading} className={buttonStyle}>Refresh queue</button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {(["pending", "approved", "rejected", "auto_rejected"] as const).map((item) => (
          <button
            key={item}
            onClick={() => { setLoading(true); setStatus(item); setOffset(0); setRefresh((v) => v + 1); }}
            className={`rounded-xl border bg-white p-5 text-left ${status === item ? "border-[#204a39]" : "border-gray-200"}`}
          >
            <p className="text-sm text-gray-500">{labels[item]}</p>
            <p className="mt-2 text-3xl font-semibold">{cases?.counts[item] ?? "-"}</p>
          </button>
        ))}
      </div>

      <section className="rounded-xl border border-gray-200 bg-white p-6">
        <h3 className="text-lg font-semibold">Suspicious activity</h3>
        <div className="mt-5 flex flex-wrap gap-3">
          <form className="flex flex-1 gap-2" onSubmit={(e) => {
            e.preventDefault();
            setLoading(true);
            setOffset(0);
            setSearch(query.trim());
            setRefresh((v) => v + 1);
          }}>
            <input aria-label="Search cases" value={query} maxLength={128} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search transaction ID or risk reason" className={`${controlStyle} min-w-0 flex-1`} />
            <button type="submit" className={buttonStyle}>Search</button>
          </form>
          <select aria-label="Case status" className={controlStyle} value={status}
            onChange={(e) => { setLoading(true); setStatus(e.target.value); setOffset(0); }}>
            <option value="all">All statuses</option>
            {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <select aria-label="Transaction type" className={controlStyle} value={txType}
            onChange={(e) => { setLoading(true); setTxType(e.target.value); setOffset(0); }}>
            <option value="all">All types</option>
            <option value="deposit">Deposits</option>
            <option value="transfer">Transfers</option>
          </select>
          <select aria-label="Sort cases" className={controlStyle} value={sort}
            onChange={(e) => { setLoading(true); setSort(e.target.value); setOffset(0); }}>
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="risk">Highest risk</option>
            <option value="amount">Largest amount</option>
          </select>
        </div>

        {error && <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
        {loading ? (
          <p className="py-12 text-center text-gray-500">Loading activity...</p>
        ) : cases?.items.length ? (
          <>
            <div className="mt-5 overflow-x-auto">
              <table className="w-full min-w-[800px] text-left text-sm">
                <thead className="border-b text-xs font-medium text-gray-500">
                  <tr>
                    <th className="py-3">Transaction</th><th>Date</th><th>Amount</th>
                    <th>Risk score</th><th>Reason</th><th>Status</th><th></th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {cases.items.map((item) => (
                    <tr key={item.transaction_id} className="hover:bg-gray-50">
                      <td className="py-4 pr-3">
                        <p className="font-medium capitalize">{item.tx_type}</p>
                        <p className="mt-1 text-xs text-gray-500">{item.transaction_id.slice(0, 8)}</p>
                      </td>
                      <td className="pr-3 text-xs text-gray-500">{new Date(item.created_at).toLocaleString()}</td>
                      <td className="pr-3 font-medium">{formatAmount(item.amount_cents, item.currency)}</td>
                      <td className="pr-3">{item.risk_score.toFixed(2)}</td>
                      <td className="max-w-xs pr-4 text-xs text-gray-600">{item.reason_message ?? "-"}</td>
                      <td className="pr-3"><StatusBadge status={item.case_status} /></td>
                      <td><button className={buttonStyle} onClick={() => openCase(item.transaction_id)}>Investigate</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <p className="py-12 text-center text-gray-500">{error ? "Unable to load activity." : "No matching suspicious activity."}</p>
        )}
        {cases && !loading && (
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 text-sm text-gray-500">
            <p>{cases.items.length ? offset + 1 : 0}-{Math.min(offset + cases.items.length, cases.total)} of {cases.total} cases</p>
            <div className="flex gap-2">
              <button disabled={offset === 0} className={buttonStyle}
                onClick={() => { setLoading(true); setOffset((v) => Math.max(0, v - pageSize)); }}>Previous</button>
              <button disabled={offset + pageSize >= cases.total} className={buttonStyle}
                onClick={() => { setLoading(true); setOffset((v) => v + pageSize); }}>Next</button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
