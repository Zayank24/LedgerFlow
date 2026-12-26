"use client";

/*
 * Deposit and transfer form for the LedgerFlow dashboard.
 *
 * Main use: validate simulated CAD amounts and submit idempotent transaction
 * requests. Used by frontend/app/page.tsx and depends on frontend/app/api.ts
 * and the /transactions/deposit and /transactions/transfer backend routes.
 */

import { useRef, useState } from "react";
import type { FormEvent } from "react";
import { apiRequest, ApiError, formatCAD } from "./api";
import type { Account } from "./api";

type Mode = "deposit" | "transfer";

// submit deposits or transfers and keep the form state synchronized
export default function TransactionForms({
  token,
  accounts,
  onSuccess,
}: {
  token: string;
  accounts: Account[];
  onSuccess: () => void;
}) {
  const [mode, setMode] = useState<Mode>("deposit");
  const [source, setSource] = useState("");
  const [destination, setDestination] = useState("");
  const [amount, setAmount] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const pending = useRef<{
    fingerprint: string;
    key: string;
  } | null>(null);

  // validate the amount and send one idempotent transaction request
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError("");
    setMessage("");

    const value = amount.trim();

    // Accept decimal-dollar input, but normalize it to integer cents before sending it.
    if (!/^\d+(\.\d{1,2})?$/.test(value)) {
      setError("Enter a valid dollar amount with up to two decimals.");
      return;
    }

    const [dollars, fraction = ""] = value.split(".");
    const cents = Number(dollars + fraction.padEnd(2, "0"));

    if (!Number.isSafeInteger(cents) || cents <= 0) {
      setError("Enter a valid positive amount.");
      return;
    }

    if (mode === "transfer" && source === destination) {
      setError("Choose two different accounts.");
      return;
    }

    // Deposit payloads omit source_account_id; transfer payloads include it through the conditional spread.
    // check the account restrictions before calling the backend
    const sourceAccount = accounts.find(
      (account) => account.id === source
    );

    const destinationAccount = accounts.find(
      (account) => account.id === destination
    );

    if (
      mode === "deposit" &&
      destinationAccount?.status === "frozen"
    ) {
      setError("Deposits are blocked on frozen accounts.");
      return;
    }

    if (
      mode === "transfer" &&
      sourceAccount &&
      ["unverified", "frozen"].includes(sourceAccount.status)
    ) {
      setError(
        "Your source account is restricted from making transfers."
      );
      return;
    }
    const payload = {
      destination_account_id: destination,
      amount_cents: cents,
      currency: "CAD",
      ...(mode === "transfer"
        ? { source_account_id: source }
        : {}),
    };

    const fingerprint = JSON.stringify({ mode, payload });

    // Reusing the key across retries prevents the same request from posting twice.
    // It changes only when the transaction inputs change or the submit succeeds.
    if (pending.current?.fingerprint !== fingerprint) {
      pending.current = {
        fingerprint,
        key: crypto.randomUUID(),
      };
    }

    setLoading(true);

    try {
      const result = await apiRequest<{ status?: string }>(
        `/transactions/${mode}`,
        token,
        {
          method: "POST",
          body: JSON.stringify({
            ...payload,
            idempotency_key: pending.current.key,
          }),
        }
      );

      setMessage(
        result.status === "posted"
          ? "Transaction posted successfully."
          : "Transaction submitted. Check your history for its status."
      );

      setAmount("");
      pending.current = null;

      onSuccess();

    } catch (err) {
  // handle errors depending on the backend response
  if (err instanceof ApiError) {
    if (err.status === 409) {
      // dont create another key and risk a duplicate payment
      setError(
        "Transaction conflict. Check your history before retrying."
      );
    } else if (err.status === 422) {
      setError(
        typeof err.detail === "string"
          ? err.detail
          : "Invalid transaction details. Check your inputs."
      );
    } else if (err.status === 403) {
      setError(
        typeof err.detail === "string"
          ? err.detail
          : "Your account is restricted from this transaction."
      );
    } else {
      setError(err.message);
    }
  } else {
    setError(
      err instanceof Error
        ? err.message
        : "Unable to submit transaction."
    );
  }
} finally {
  // finished processing, enable the form again
  setLoading(false);
}
  }

  const inputStyle =
    "mt-2 w-full rounded-lg border border-gray-300 bg-white p-3 text-sm";

  return (
    <section className="bg-white rounded-xl border border-gray-200 p-6">

      <div className="flex gap-3 mb-6">
        {(["deposit", "transfer"] as Mode[]).map((item) => (
          <button
            key={item}
            disabled={loading}
            onClick={() => {
              setMode(item);
              setError("");
              setMessage("");
              setDestination("");
            }}
            className={`rounded-lg px-5 py-3 text-sm font-medium capitalize ${
              mode === item
                ? "bg-[#204a39] text-white"
                : "bg-gray-100 text-gray-600"
            }`}
          >
            {item}
          </button>
        ))}
      </div>

      <h3 className="text-xl font-semibold">
        {mode === "deposit"
          ? "Deposit simulated funds"
          : "Transfer funds"}
      </h3>

      <p className="text-gray-500 text-sm mt-2 mb-6">
        All transactions use simulated CAD funds.
      </p>
      {/* show the restrictions before the user submits anything */}
      <div className="mb-6 rounded-lg bg-amber-50 border border-amber-200 p-4 text-sm text-amber-800">
        {mode === "deposit"
          ? "Deposits are allowed on unverified accounts, but not frozen accounts."
          : "Unverified and frozen accounts are restricted from making transfers."}
      </div>

      <form onSubmit={submit} className="space-y-5">

        {mode === "transfer" && (
          <label className="block text-sm font-medium">
            From account

            <select
              required
              disabled={loading}
              value={source}
              onChange={(e) => setSource(e.target.value)}
              className={inputStyle}
            >
              <option value="">Select source account</option>

              {accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.currency} · {account.id.slice(0, 8)}
                  {" · "}
                  {formatCAD(account.balance_cents)}
                  {" · "}
                  {account.status.replace(/_/g, " ")}
                </option>
              ))}
            </select>
          </label>
        )}

        <label className="block text-sm font-medium">
          {mode === "deposit"
            ? "Deposit into"
            : "To account"}

          <select
            required
            disabled={loading}
            value={destination}
            onChange={(e) => setDestination(e.target.value)}
            className={inputStyle}
          >
            <option value="">Select destination account</option>

            {accounts
              .filter(
                (account) =>
                  mode === "deposit" || account.id !== source
              )
              .map((account) => (
                <option key={account.id} value={account.id}>
                  {account.currency} · {account.id.slice(0, 8)}
                  {" · "}
                  {formatCAD(account.balance_cents)}
                  {" · "}
                  {account.status.replace(/_/g, " ")}
                </option>
              ))}
          </select>
        </label>

        <label className="block text-sm font-medium">
          Amount (CAD)

          <input
            required
            disabled={loading}
            type="text"
            inputMode="decimal"
            placeholder="0.00"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            className={inputStyle}
          />
        </label>

        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}

        {message && (
          <p role="status" className="text-sm text-green-700">
            {message}
          </p>
        )}

        <button
          disabled={
            loading ||
            accounts.length < (mode === "transfer" ? 2 : 1)
          }
          className="w-full bg-[#204a39] text-white rounded-lg p-3 font-medium disabled:opacity-50"
        >
          {loading
            ? "Processing..."
            : mode === "deposit"
            ? "Deposit funds"
            : "Transfer funds"}
        </button>
      </form>
    </section>
  );
}