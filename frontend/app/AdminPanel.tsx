"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "./api";
import AdminOperations from "./AdminOperations";
import OperationsDashboard from "./OperationsDashboard";
import ReconciliationDashboard from "./ReconciliationDashboard";
import MetricsDashboard from "./MetricsDashboard";
import AuditLogs from "./AuditLogs";
import ReconciliationSandbox from "./ReconciliationSandbox";

type VerificationRequest = {
  id: string;
  user_id: string;
  email: string;
  status: string;
  created_at: string;
};

export default function AdminPanel({
  token,
}: {
  token: string;
}) {
  const [active, setActive] = useState<"Operations" | "Verification" | "Accounts" | "Reconciliation" | "Sandbox" | "Analytics" | "Audit logs">("Operations");
  const [requests, setRequests] = useState<VerificationRequest[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [refresh, setRefresh] = useState(0);

  // get all pending verification requests
  useEffect(() => {
    if (active !== "Verification") return;
    const controller = new AbortController();

    apiRequest<VerificationRequest[]>(
      "/admin/verifications",
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setRequests(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err.message);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [token, refresh, active]);

  // approve or reject the selected verification request
  async function review(
    id: string,
    decision: "approve" | "reject"
  ) {
    const decisionNotes = notes[id]?.trim();

    if (!decisionNotes) {
      setError("Enter a reason for your decision.");
      return;
    }

    setBusy(id);
    setError("");
    setMessage("");

    try {
      await apiRequest(
        `/admin/verifications/${id}/${decision}`,
        token,
        {
          method: "POST",
          body: JSON.stringify({
            notes: decisionNotes
          })
        }
      );

      // remove the request once its been reviewed
      setRequests((previous) =>
        previous.filter((request) => request.id !== id)
      );

      setMessage(`Verification ${decision === "approve"
        ? "approved"
        : "rejected"} successfully.`);

    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to review verification."
      );
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="min-h-screen bg-[#f5f6f3] text-[#202923] p-10">

      <header className="mb-8">
        <h1 className="text-3xl font-semibold">
          Admin dashboard
        </h1>

        <p className="mt-2 text-gray-500">
          Manage investigations, reconciliation and sandbox accounts.
        </p>
      </header>

      <nav aria-label="Admin sections" className="mb-6 flex flex-wrap gap-2 border-b border-gray-200">
        {(["Operations", "Verification", "Accounts", "Reconciliation", "Sandbox", "Analytics", "Audit logs"] as const).map((tab) => (
          <button
            key={tab}
            disabled={busy !== null}
            onClick={() => {
              if (tab === "Verification" && active !== tab) setLoading(true);
              setActive(tab);
            }}
            aria-current={active === tab ? "page" : undefined}
            className={`border-b-2 px-5 py-3 text-sm font-medium ${
              active === tab
                ? "border-[#204a39] text-[#204a39]"
                : "border-transparent text-gray-500 hover:text-gray-800"
            }`}
          >
            {tab}
          </button>
        ))}
      </nav>

      {/* keep the verification queue and account controls in their own tabs */}
      {active === "Operations" && <OperationsDashboard token={token} />}
      {active === "Accounts" && <AdminOperations token={token} />}
      {active === "Reconciliation" && <ReconciliationDashboard token={token} />}
      {active === "Sandbox" && <ReconciliationSandbox token={token} />}
      {active === "Analytics" && <MetricsDashboard token={token} />}
      {active === "Audit logs" && <AuditLogs token={token} />}
      {active === "Verification" && (
      <section className="rounded-xl border border-gray-200 bg-white p-6">
        <div className="flex justify-between items-center mb-6">
          <div>
            <h2 className="text-xl font-semibold">
              Verification queue
            </h2>

            <p className="text-sm text-gray-500 mt-1">
              {requests.length} pending requests
            </p>
          </div>

          <button
            disabled={loading || busy !== null}
            onClick={() => {
              setLoading(true);
              setRefresh((value) => value + 1);
            }}
            className="rounded-lg border px-4 py-2 text-sm"
          >
            Refresh
          </button>
        </div>

        {error && (
          <p role="alert" className="mb-4 bg-red-50 text-red-700 rounded-lg p-4 text-sm">
            {error}
          </p>
        )}

        {message && (
          <p role="status" className="mb-4 bg-green-50 text-green-700 rounded-lg p-4 text-sm">
            {message}
          </p>
        )}

        {loading ? (
          <p className="text-gray-500 py-8">
            Loading requests...
          </p>
        ) : requests.length === 0 ? (
          <p className="text-center text-gray-500 py-12">
            {error
              ? "Unable to load pending requests."
              : "No pending verification requests."}
          </p>
        ) : (
          <div className="space-y-4">
            {requests.map((request) => (
              <article
                key={request.id}
                className="rounded-xl border border-gray-200 p-5"
              >
                <div className="flex justify-between items-center">
                  <h3 className="font-semibold">
                    {request.email}
                  </h3>

                  <span className="rounded-full bg-amber-100 text-amber-800 px-3 py-1 text-xs">
                    Pending
                  </span>
                </div>

                <p className="text-sm text-gray-500 mt-2">
                  Submitted: {new Date(
                    request.created_at
                  ).toLocaleString()}
                </p>

                <label className="block mt-5 text-sm font-medium">
                  Decision notes

                  <textarea
                    value={notes[request.id] ?? ""}
                    maxLength={500}
                    disabled={busy !== null}
                    onChange={(e) =>
                      setNotes((previous) => ({
                        ...previous,
                        [request.id]: e.target.value
                      }))
                    }
                    placeholder="Enter the reason for your decision..."
                    className="mt-2 w-full rounded-lg border border-gray-300 p-3"
                  />
                </label>

                <div className="flex gap-3 mt-4">
                  <button
                    disabled={busy !== null}
                    onClick={() => review(request.id, "approve")}
                    className="rounded-lg bg-[#204a39] px-5 py-3 text-sm text-white disabled:opacity-50"
                  >
                    Approve
                  </button>

                  <button
                    disabled={busy !== null}
                    onClick={() => review(request.id, "reject")}
                    className="rounded-lg border border-red-300 px-5 py-3 text-sm text-red-700 disabled:opacity-50"
                  >
                    Reject
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
      )}
    </main>
  );
}
