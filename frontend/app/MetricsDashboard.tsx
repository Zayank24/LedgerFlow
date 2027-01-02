"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "./api";

type ClassMetric = { label: string; precision: number; recall: number; f1: number; support: number };
type ModelMetric = {
  name: string;
  macro_f1: number;
  roc_auc: number;
  log_loss: number;
  accuracy: number;
  test_samples: number;
  classes: ClassMetric[];
  confusion_matrix: number[][];
};

type ModelEvaluation = {
  selected_model: string;
  artifact_present: boolean;
  dataset_rows: number;
  train_rows: number;
  test_rows: number;
  class_order: string[];
  label_provenance: string;
  models: ModelMetric[];
};

type Metrics = {
  window_days: number;
  from_at: string;
  to_at: string;
  total_transactions: number;
  transaction_counts: Record<string, number>;
  flagged_transactions: number;
  flagged_rate: number | null;
  rejection_rate: number | null;
  review_counts: Record<string, number>;
  auto_rejected: number;
  posted_volume_cents: Record<string, number>;
  reasons: { reason: string; count: number }[];
  model: ModelEvaluation | null;
};

const panel = "rounded-xl border border-gray-200 bg-white p-6";
const button = "rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm disabled:opacity-50";

const percent = (value: number | null) => value === null ? "-" : `${(value * 100).toFixed(1)}%`;
const label = (value: string) => value.replace(/_/g, " ");
const currency = (cents: number, code: string) =>
  new Intl.NumberFormat("en-CA", { style: "currency", currency: code }).format(cents / 100);

export default function MetricsDashboard({ token }: { token: string }) {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<Metrics | null>(null);
  const [selectedModel, setSelectedModel] = useState("");
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");

  // live sandbox outcomes and saved model evaluation are different datasets
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Metrics>(`/admin/reporting/metrics?days=${days}`, token, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) {
          setData(result);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setData(null);
          setError(err instanceof Error ? err.message : "Unable to load metrics.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [token, days, refresh]);

  const model = data?.model;
  const displayedModel = model
    ? model.models.find((item) => item.name === selectedModel)
      ?? model.models.find((item) => item.name === model.selected_model)
    : undefined;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Risk &amp; performance analytics</h2>
          <p className="mt-1 text-sm text-gray-500">Monitor sandbox transaction outcomes and model evaluation.</p>
        </div>
        <div className="flex gap-2">
          <select aria-label="Metrics time range" value={days} className={button} onChange={(e) => {
            setLoading(true);
            setDays(Number(e.target.value));
          }}>
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
          <button className={button} disabled={loading} onClick={() => { setLoading(true); setRefresh((v) => v + 1); }}>Refresh metrics</button>
        </div>
      </header>

      {error && <p role="alert" className="rounded-lg bg-red-50 p-4 text-sm text-red-700">{error}</p>}
      {loading ? <p className="py-12 text-center text-gray-500">Loading metrics...</p> : data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {[
              { label: "Persisted transactions", value: data.total_transactions.toLocaleString() },
              { label: "Flagged by risk rules", value: data.flagged_transactions.toLocaleString() },
              { label: "Flagged rate", value: percent(data.flagged_rate) },
              { label: "Rejection rate", value: percent(data.rejection_rate) },
            ].map((item) => (
              <div key={item.label} className={panel}>
                <p className="text-sm text-gray-500">{item.label}</p>
                <p className="mt-3 text-3xl font-semibold">{item.value}</p>
              </div>
            ))}
          </div>

          <p className="text-sm text-gray-500">
            Persisted sandbox deposits and transfers created in the selected window.
            Status is current; validation failures without a transaction record are excluded.
            Flags are risk signals, not confirmed fraud.
          </p>

          <div className="grid gap-5 lg:grid-cols-2">
            <section className={panel}>
              <h3 className="text-lg font-semibold">Transaction outcomes</h3>
              <div className="mt-5 space-y-4">
                {Object.entries(data.transaction_counts).map(([status, count]) => {
                  const width = data.total_transactions ? count / data.total_transactions * 100 : 0;
                  const color = status === "posted" ? "bg-[#48765c]" : status === "rejected" || status === "failed" ? "bg-red-400" : "bg-amber-400";
                  return (
                    <div key={status}>
                      <div className="flex justify-between text-sm"><span className="capitalize">{label(status)}</span><span>{count}</span></div>
                      <div className="mt-2 h-2 rounded-full bg-gray-100">
                        <div className={`h-2 rounded-full ${color}`} style={{ width: `${width}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
              <div className="mt-5 border-t border-gray-200 pt-4">
                <p className="text-sm font-medium text-gray-500">Gross posted transaction value</p>
                {Object.entries(data.posted_volume_cents).length
                  ? Object.entries(data.posted_volume_cents).map(([code, cents]) => <p key={code} className="mt-2 text-2xl font-semibold">{currency(cents, code)}</p>)
                  : <p className="mt-2 text-sm text-gray-500">No posted transactions in this window.</p>}
              </div>
            </section>

            <section className={panel}>
              <h3 className="text-lg font-semibold">Review outcomes</h3>
              <div className="mt-4 grid grid-cols-2 gap-3">
                {[
                  { label: "Pending reviews", value: data.review_counts.pending ?? 0 },
                  { label: "Manual approvals", value: data.review_counts.approved ?? 0 },
                  { label: "Manual rejections", value: data.review_counts.rejected ?? 0 },
                  { label: "Automatic rejections", value: data.auto_rejected },
                ].map((item) => (
                  <div key={item.label} className="rounded-lg border border-gray-200 p-4">
                    <p className="text-xs text-gray-500">{item.label}</p>
                    <p className="mt-2 text-2xl font-semibold">{item.value}</p>
                  </div>
                ))}
              </div>
              <h4 className="mt-6 text-sm font-medium">Original risk reasons</h4>
              <div className="mt-3 space-y-3">
                {data.reasons.map((item) => (
                  <div key={item.reason} className="flex justify-between gap-3 border-b border-gray-100 pb-2 text-sm">
                    <span className="capitalize">{label(item.reason)}</span><span className="font-medium">{item.count}</span>
                  </div>
                ))}
                {data.reasons.length === 0 && <p className="text-sm text-gray-500">No risk flags in this window.</p>}
              </div>
            </section>
          </div>

          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h3 className="text-lg font-semibold">ML model evaluation</h3>
              {model && <span className={`rounded-full px-3 py-1 text-xs ${model.artifact_present ? "bg-green-100 text-green-700" : "bg-amber-100 text-amber-800"}`}>
                {model.artifact_present ? "Model artifact present" : "Model artifact missing"}
              </span>}
            </div>
            {!model ? <p className="mt-4 text-sm text-gray-500">Model evaluation metadata is unavailable. Train/export the ML pipeline to populate these metrics.</p> : (
              <>
                <p className="mt-2 text-sm text-gray-500">{model.label_provenance}</p>
                <p className="mt-3 text-sm">
                  Selected model: <strong className="capitalize">{label(model.selected_model)}</strong>
                  {" / "}{model.dataset_rows} unique rows / {model.train_rows} train / {model.test_rows} test
                </p>
                <div className="mt-5 overflow-x-auto">
                  <table className="w-full min-w-[580px] text-left text-sm">
                    <thead className="border-b border-gray-200 text-xs text-gray-500">
                      <tr><th className="py-3">Model</th><th>Macro F1</th><th>ROC AUC (OVR)</th><th>Accuracy</th><th>Log loss</th></tr>
                    </thead>
                    <tbody className="divide-y divide-gray-200">
                      {model.models.map((item) => (
                        <tr key={item.name}>
                          <td className="py-4 capitalize">
                            {label(item.name)}
                            {item.name === model.selected_model && <span className="ml-2 rounded-full bg-green-100 px-2 py-1 text-xs text-green-700">Selected</span>}
                          </td>
                          <td>{percent(item.macro_f1)}</td><td>{percent(item.roc_auc)}</td><td>{percent(item.accuracy)}</td><td>{item.log_loss.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {displayedModel && (
                  <>
                    <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-gray-200 pt-5">
                      <h4 className="font-medium">Class performance</h4>
                      <select aria-label="Model to inspect" className={button} value={displayedModel.name} onChange={(e) => setSelectedModel(e.target.value)}>
                        {model.models.map((item) => <option key={item.name} value={item.name}>{label(item.name)}</option>)}
                      </select>
                    </div>
                    <div className="mt-4 grid gap-5 lg:grid-cols-2">
                      <div className="overflow-x-auto">
                        <table className="w-full min-w-[350px] text-left text-sm">
                          <thead className="border-b border-gray-200 text-xs text-gray-500">
                            <tr><th className="py-3">Class</th><th>Precision</th><th>Recall</th><th>F1</th><th>Samples</th></tr>
                          </thead>
                          <tbody className="divide-y divide-gray-200">
                            {displayedModel.classes.map((item) => (
                              <tr key={item.label}>
                                <td className="py-3 capitalize">{label(item.label)}</td><td>{percent(item.precision)}</td>
                                <td>{percent(item.recall)}</td><td>{percent(item.f1)}</td><td>{item.support}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div className="overflow-x-auto">
                        <h5 className="text-sm font-medium">Confusion matrix</h5>
                        <p className="mt-1 text-xs text-gray-500">Actual class (rows) vs predicted class (columns).</p>
                        <table className="mt-3 w-full min-w-[280px] text-center text-sm">
                          <thead className="text-xs text-gray-500">
                            <tr><th></th>{model.class_order.map((item) => <th key={item} className="py-2 capitalize">{label(item)}</th>)}</tr>
                          </thead>
                          <tbody>
                            {displayedModel.confusion_matrix.map((row, i) => (
                              <tr key={i}>
                                <th className="pr-2 text-left text-xs font-normal capitalize text-gray-500">{label(model.class_order[i])}</th>
                                {row.map((count, j) => (
                                  <td key={j} className={`border-2 border-white p-3 ${i === j ? "bg-green-100" : count ? "bg-red-100" : "bg-gray-100"}`}>{count}</td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </>
                )}
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}
