"use client";

import { useEffect, useState } from "react";
import { apiRequest, formatCAD } from "./api";

type ManagedAccount = {
  id: string;
  email: string;
  status: string;
  currency: string;
};

type RiskReview = {
  id: string;
  transaction_id: string;
  tx_type: string;
  amount_cents: number;
  currency: string;
  status: string;
  risk_score: number | null;
  reason_code: string | null;
  reason_message: string | null;
  created_at: string;
};

export default function AdminOperations({
  token,
}: {
  token: string;
}) {
  const [accounts, setAccounts] = useState<ManagedAccount[]>([]);
  const [reviews, setReviews] = useState<RiskReview[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [refresh, setRefresh] = useState(0);

  // load customer accounts and pending risk reviews
  useEffect(() => {
    const controller = new AbortController();

    Promise.all([
      apiRequest<ManagedAccount[]>(
        "/admin/accounts",
        token,
        { signal: controller.signal }
      ),
      apiRequest<RiskReview[]>(
        "/admin/reviews",
        token,
        { signal: controller.signal }
      )
    ])
      .then(([accountData, reviewData]) => {
        setAccounts(accountData);
        setReviews(reviewData);
        setError("");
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
  }, [token, refresh]);

  // freeze or unfreeze the selected account
  async function changeStatus(
    account: ManagedAccount,
    action: "freeze" | "unfreeze"
  ) {
    const reason = notes[account.id]?.trim();

    if (!reason) {
      setError("Enter a reason before changing the account status.");
      return;
    }

    setBusy(account.id);
    setError("");
    setMessage("");

    try {
      const updated = await apiRequest<ManagedAccount>(
        `/admin/accounts/${account.id}/${action}`,
        token,
        {
          method: "POST",
          body: JSON.stringify({ notes: reason })
        }
      );

      setAccounts((previous) =>
        previous.map((item) =>
          item.id === updated.id ? updated : item
        )
      );

      setMessage(
        `Account status updated to ${updated.status}.`
      );

    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to update account."
      );
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-6 mt-6">

      <div className="flex justify-end">
        <button
          disabled={loading || busy !== null}
          onClick={() => {
            setLoading(true);
            setRefresh((value) => value + 1);
          }}
          className="rounded-lg border bg-white px-4 py-2 text-sm"
        >
          Refresh operations
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-red-50 text-red-700 p-4 text-sm">
          {error}
        </p>
      )}

      {message && (
        <p role="status" className="rounded-lg bg-green-50 text-green-700 p-4 text-sm">
          {message}
        </p>
      )}

      <section className="rounded-xl border border-gray-200 bg-white p-6">

        <h2 className="text-xl font-semibold mb-5">
          Account management
        </h2>

        {loading ? (
          <p className="text-gray-500">Loading accounts...</p>
        ) : accounts.length === 0 ? (
          <p className="text-gray-500">
            {error ? "Unable to load accounts." : "No accounts found."}
          </p>
        ) : (
          <div className="space-y-4">
            {accounts.map((account) => (
              <article
                key={account.id}
                className="rounded-lg border border-gray-200 p-4"
              >
                <div className="flex justify-between items-center">
                  <div>
                    <p className="font-medium">{account.email}</p>
                    <p className="text-xs text-gray-500 mt-1">
                      {account.currency} · {account.id}
                    </p>
                  </div>

                  <span className={`rounded-full px-3 py-1 text-xs capitalize ${
                    account.status === "verified"
                      ? "bg-green-100 text-green-700"
                      : account.status === "frozen"
                      ? "bg-red-100 text-red-700"
                      : "bg-amber-100 text-amber-800"
                  }`}>
                    {account.status.replace(/_/g, " ")}
                  </span>
                </div>

                {account.status !== "closed" && (
                  <div className="flex gap-3 mt-4">
                    <input
                      value={notes[account.id] ?? ""}
                      maxLength={500}
                      disabled={busy !== null}
                      onChange={(e) =>
                        setNotes((previous) => ({
                          ...previous,
                          [account.id]: e.target.value
                        }))
                      }
                      aria-label="Reason for account status change"
                      placeholder="Reason for status change"
                      className="flex-1 rounded-lg border border-gray-300 p-3 text-sm"
                    />

                    <button
                      disabled={busy !== null}
                      onClick={() =>
                        changeStatus(
                          account,
                          account.status === "frozen"
                            ? "unfreeze"
                            : "freeze"
                        )
                      }
                      className="rounded-lg border border-gray-300 px-4 py-3 text-sm disabled:opacity-50"
                    >
                      {account.status === "frozen"
                        ? "Unfreeze"
                        : "Freeze"}
                    </button>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </section>

      <section className="rounded-xl border border-gray-200 bg-white p-6">
        <h2 className="text-xl font-semibold">
          Transaction review queue
        </h2>

        <p className="mt-1 text-sm text-gray-500">
          Transactions held by the risk engine.
        </p>

        {loading ? (
          <p className="mt-6 text-gray-500">Loading reviews...</p>
        ) : reviews.length === 0 ? (
          <p className="py-12 text-center text-gray-500">
            {error
              ? "Unable to load reviews."
              : "No pending transaction reviews."}
          </p>
        ) : (
          <div className="space-y-4 mt-6">
            {reviews.map((review) => (
              <article
                key={review.id}
                className="rounded-lg border border-gray-200 p-5"
              >
                <div className="flex justify-between">
                  <h3 className="font-semibold capitalize">
                    {review.tx_type.replace(/_/g, " ")}
                  </h3>

                  <span className="rounded-full bg-amber-100 text-amber-800 px-3 py-1 text-xs">
                    Under review
                  </span>
                </div>

                <p className="text-2xl font-semibold mt-3">
                  {formatCAD(review.amount_cents)}
                </p>

                <p className="text-sm text-gray-600 mt-3">
                  {review.reason_message ?? "Manual review required."}
                </p>

                <p className="text-xs text-gray-500 mt-2">
                  Risk score: {review.risk_score ?? "Unavailable"}
                  {" · "}
                  {new Date(review.created_at).toLocaleString()}
                </p>

                <p className="text-xs text-gray-400 mt-2 break-all">
                  {review.transaction_id}
                </p>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}