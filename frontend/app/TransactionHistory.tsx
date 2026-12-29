"use client";

/*
 * Shows recent transactions and their current status.
 * Makes it clear which transactions have actually been posted.
 */

import { useEffect, useState } from "react";
import { apiRequest, formatCAD } from "./api";

type Transaction = {
  id: string;
  tx_type: string;
  status: string;
  amount_cents: number;
  currency: string;
  direction: "incoming" | "outgoing" | "internal";
  created_at: string;
};

export default function TransactionHistory({
  token,
  refresh = 0,
}: {
  token: string;
  refresh?: number;
}) {
  const [transactions, setTransactions] =
    useState<Transaction[] | null>(null);

  const [error, setError] = useState("");

  // get the latest 50 transactions
  useEffect(() => {
    const controller = new AbortController();

    apiRequest<Transaction[]>(
      "/transactions/history?limit=50",
      token,
      { signal: controller.signal }
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setTransactions(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err.message);
          setTransactions(null);
        }
      });

    return () => controller.abort();
  }, [token, refresh]);

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-6">
      <div className="mb-6">
        <h3 className="text-xl font-semibold">
          Transaction history
        </h3>

        <p className="mt-1 text-sm text-gray-500">
          Your latest 50 transactions
        </p>
      </div>

      {error ? (
        <p role="alert" className="text-red-600 text-sm">
          {error}
        </p>
      ) : transactions === null ? (
        <p className="py-12 text-center text-gray-500">
          Loading transactions...
        </p>
      ) : transactions.length === 0 ? (
        <div className="py-16 text-center">
          <h4 className="font-medium">
            No transactions yet
          </h4>

          <p className="text-sm text-gray-500 mt-2">
            Your deposits and transfers will appear here.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="border-b text-gray-500">
              <tr>
                <th className="py-3">Transaction</th>
                <th className="py-3">Date</th>
                <th className="py-3">Status</th>
                <th className="py-3 text-right">Amount</th>
              </tr>
            </thead>

            <tbody className="divide-y">
              {transactions.map((tx) => (
                <tr key={tx.id}>
                  <td className="py-4 capitalize">
                    {tx.tx_type.replace(/_/g, " ")}

                    <p className="text-xs text-gray-500">
                      {tx.direction}
                    </p>
                  </td>

                  <td className="py-4 text-gray-500">
                    {new Date(tx.created_at).toLocaleDateString(
                      "en-CA"
                    )}
                  </td>

                  <td className="py-4">
                    <span
                      className={`rounded-full px-3 py-1 text-xs capitalize ${
                        tx.status === "posted"
                          ? "bg-green-100 text-green-700"
                          : ["failed", "rejected"].includes(tx.status)
                          ? "bg-red-100 text-red-700"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {tx.status.replace(/_/g, " ")}
                    </span>
                  </td>

                  <td
                    className={`py-4 text-right font-medium ${
                      tx.direction === "incoming" &&
                      tx.status === "posted"
                        ? "text-green-700"
                        : "text-gray-800"
                    }`}
                  >
                    {/* only show money as added or removed if it posted */}
                    {tx.status === "posted"
                      ? tx.direction === "incoming"
                        ? "+"
                        : tx.direction === "outgoing"
                        ? "-"
                        : ""
                      : ""}

                    {formatCAD(tx.amount_cents)}

                    {/* make it clear that held funds arent credited yet */}
                    {tx.status !== "posted" && (
                      <p className="text-xs font-normal text-gray-500 mt-1">
                        {tx.direction === "incoming"
                          ? ["under_review", "pending"].includes(tx.status)
                            ? "Not credited yet"
                            : "Not credited"
                          : "Not posted"}
                      </p>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}