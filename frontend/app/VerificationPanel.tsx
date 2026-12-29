"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "./api";

type Verification = {
  id: string;
  status: string;
  notes: string | null;
  created_at: string;
};

export default function VerificationPanel({
  token,
  onRefresh,
}: {
  token: string;
  onRefresh?: () => void;
}) {
  const [record, setRecord] = useState<Verification | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);

  // get the user's current verification status
  useEffect(() => {
    const controller = new AbortController();

    apiRequest<Verification | null>(
      "/verification/me",
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setRecord(data);
          setError("");
          setLoadFailed(false);

          // refresh account permissions after checking verification
          onRefresh?.();
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err.message);
          setLoadFailed(true);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [token, refresh, onRefresh]);

  // submit the simulated verification request
  async function requestVerification() {
    if (!confirmed) return;

    setSubmitting(true);
    setError("");

    try {
      const result = await apiRequest<Verification>(
        "/verification/request",
        token,
        {
          method: "POST",
          body: JSON.stringify({
            confirm_sandbox: true,
          }),
        }
      );

      setRecord(result);
      setConfirmed(false);
      onRefresh?.();

    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to submit verification."
      );
    } finally {
      setSubmitting(false);
    }
  }

  const status = record?.status ?? "unverified";

  const statusStyle =
    status === "approved"
      ? "bg-green-100 text-green-700"
      : status === "rejected"
      ? "bg-red-100 text-red-700"
      : "bg-amber-100 text-amber-800";

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-8">
      <div className="flex justify-between items-center">
        <h3 className="text-xl font-semibold">
          Identity verification
        </h3>

        {!loading && !loadFailed && (
          <span
            className={`rounded-full px-3 py-1 text-sm capitalize ${statusStyle}`}
          >
            {status === "approved" ? "Verified" : status}
          </span>
        )}
      </div>

      {loading ? (
        <p className="mt-6 text-gray-500">
          Loading verification status...
        </p>
      ) : loadFailed ? (
        <p className="mt-6 text-gray-500">
          Unable to load verification status.
        </p>
      ) : status === "approved" ? (
        <div className="mt-6 rounded-lg bg-green-50 p-5 text-green-800">
          <p className="font-medium">
            Your identity has been verified.
          </p>

          <p className="mt-2 text-sm">
            Account-specific risk restrictions still apply.
          </p>
        </div>
      ) : status === "pending" ? (
        <div className="mt-6 rounded-lg bg-amber-50 p-5 text-amber-800">
          Your verification request is awaiting admin review.
          Existing account restrictions remain in place.
        </div>
      ) : (
        <div className="mt-6">
          <p className="text-gray-600">
            Submit an identity verification request to unlock
            eligible account permissions.
          </p>

          {status === "rejected" && record?.notes && (
            <p className="mt-4 rounded-lg bg-red-50 p-4 text-red-700">
              {record.notes}
            </p>
          )}

          <label className="mt-6 flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />

            I confirm this is a simulated verification request.
          </label>

          <button
            disabled={!confirmed || submitting}
            onClick={requestVerification}
            className="mt-6 rounded-lg bg-[#204a39] px-5 py-3 text-white disabled:opacity-50"
          >
            {submitting
              ? "Submitting..."
              : "Request verification"}
          </button>
        </div>
      )}

      {error && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          {error}
        </p>
      )}

      <button
        disabled={loading || submitting}
        onClick={() => {
          setLoading(true);
          setRefresh((value) => value + 1);
        }}
        className="mt-6 text-sm text-gray-500 underline"
      >
        Refresh status
      </button>
    </section>
  );
}