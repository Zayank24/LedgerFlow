"use client";

/*
 * Main LedgerFlow dashboard.
 * Connects accounts, transactions, verification and admin views.
 */

import AuthGate from "./AuthGate";
import { useCallback, useEffect, useState } from "react";
import { apiRequest, formatCAD } from "./api";
import type { Account } from "./api";
import TransactionHistory from "./TransactionHistory";
import TransactionForms from "./TransactionForms";
import VerificationPanel from "./VerificationPanel";
import AdminPanel from "./AdminPanel";
import AccountRestrictions from "./AccountRestrictions";

const sections = {
  Overview: "Your financial activity at a glance.",
  Accounts: "Create and manage your financial accounts.",
  Transactions: "Monitor and review your money movements.",
  Verification: "Manage your identity verification.",
  Operations: "Manage risk, compliance and reconciliation.",
  Sandbox: "Simulate transactions and test system reliability.",
};

type Section = keyof typeof sections;

function Dashboard({ token }: { token: string }) {
  const [active, setActive] = useState<Section>("Overview");
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);

  // refresh balances and permissions without reloading the page
  const refreshAccounts = useCallback(() => {
    setLoading(true);
    setRefresh((value) => value + 1);
  }, []);

  // load accounts from the backend
  useEffect(() => {
    const controller = new AbortController();

    apiRequest<Account[]>("/accounts", token, {
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setAccounts(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setAccounts(null);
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

  // create a new sandbox account
  async function createAccount() {
    setCreating(true);
    setError("");

    try {
      const account = await apiRequest<Account>(
        "/accounts",
        token,
        {
          method: "POST",
          body: JSON.stringify({ currency: "CAD" }),
        }
      );

      setAccounts((previous) => [
        ...(previous ?? []),
        account,
      ]);

      setActive("Accounts");
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to create account"
      );
    } finally {
      setCreating(false);
    }
  }

  const totalBalance =
    accounts?.reduce(
      (total, account) => total + account.balance_cents,
      0
    ) ?? 0;

  // count how many accounts are verified
  const verifiedAccounts =
    accounts?.filter(
      (account) => account.status === "verified"
    ).length ?? 0;

  return (
    <div className="min-h-screen bg-[#f5f6f3] text-[#202923] flex">
      {/* sidebar */}
      <aside className="w-64 shrink-0 bg-white border-r border-gray-200 p-6 flex flex-col">
        <h1 className="text-2xl font-semibold tracking-tight">
          LedgerFlow
        </h1>

        <p className="text-sm text-gray-500 mt-1">
          Financial sandbox
        </p>

        <nav className="mt-10 space-y-2">
          {(Object.keys(sections) as Section[]).map(
            (section) => (
              <button
                key={section}
                onClick={() => setActive(section)}
                className={`w-full text-left px-4 py-3 rounded-lg transition ${
                  active === section
                    ? "bg-[#dce9e1] text-[#20563c] font-medium"
                    : "hover:bg-gray-100 text-gray-600"
                }`}
              >
                {section}
              </button>
            )
          )}
        </nav>

        <div className="mt-auto pt-8 text-xs text-gray-500">
          Development environment
        </div>
      </aside>

      {/* main dashboard */}
      <main className="flex-1 min-w-0 p-10">
        <header className="flex justify-between items-center mb-10">
          <div>
            <h2 className="text-3xl font-semibold">
              {active}
            </h2>

            <p className="text-gray-500 mt-2">
              {sections[active]}
            </p>
          </div>

          <span className="bg-[#dce9e1] text-[#20563c] px-4 py-2 rounded-full text-sm">
            Sandbox mode
          </span>
        </header>

        {error && (
          <div
            role="alert"
            className="mb-6 rounded-xl bg-red-50 p-4 text-red-700 text-sm"
          >
            {error}

            <button
              className="ml-4 underline"
              onClick={() => {
                setError("");
                refreshAccounts();
              }}
            >
              Retry
            </button>
          </div>
        )}

        {active === "Overview" ? (
          <>
            <div className="bg-[#204a39] text-white rounded-2xl p-8">
              <p className="text-green-100 text-sm">
                Total ledger balance
              </p>

              <h3 className="text-5xl font-semibold mt-4">
                {loading
                  ? "Loading..."
                  : accounts
                  ? formatCAD(totalBalance)
                  : "Unavailable"}
              </h3>

              <p className="text-green-100 mt-4 text-sm">
                Simulated CAD funds
              </p>

              <button
                disabled={creating || loading || accounts === null}
                onClick={createAccount}
                className="mt-6 bg-white text-[#204a39] px-5 py-3 rounded-lg font-medium disabled:opacity-50"
              >
                {creating ? "Creating..." : "Create account"}
              </button>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-5 mt-6">
              {[
                {
                  label: "Financial accounts",
                  value: accounts?.length ?? "-",
                },
                {
                  label: "Verified accounts",
                  value: accounts ? verifiedAccounts : "-",
                },
                {
                  label: "Transactions",
                  value: "-",
                },
              ].map(({ label, value }) => (
                <div
                  key={label}
                  className="bg-white border border-gray-200 rounded-xl p-6"
                >
                  <p className="text-sm text-gray-500">
                    {label}
                  </p>

                  <p className="text-3xl font-semibold mt-3">
                    {value}
                  </p>
                </div>
              ))}
            </div>

            <section className="mt-8 bg-white border border-gray-200 rounded-xl p-6">
              <h3 className="text-lg font-medium">
                Your accounts
              </h3>

              {accounts?.length ? (
                <div className="mt-4 divide-y">
                  {accounts.map((account) => (
                    <div
                      key={account.id}
                      className="flex justify-between items-center py-4"
                    >
                      <div>
                        <p className="font-medium">
                          {account.currency} account
                        </p>

                        <p className="text-sm text-gray-500">
                          {account.id.slice(0, 8)}
                        </p>
                      </div>

                      <div className="text-right">
                        <p className="font-semibold">
                          {formatCAD(account.balance_cents)}
                        </p>

                        <p className="text-xs capitalize text-gray-500">
                          {account.status.replace(/_/g, " ")}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-gray-400 text-sm py-12 text-center">
                  {loading
                    ? "Loading accounts..."
                    : accounts
                    ? "No accounts created yet"
                    : "Unable to load accounts"}
                </p>
              )}
            </section>
          </>
        ) : active === "Accounts" ? (
          <>
            <button
              onClick={createAccount}
              disabled={creating || loading || accounts === null}
              className="bg-[#204a39] text-white px-5 py-3 rounded-lg font-medium mb-6 disabled:opacity-50"
            >
              {creating ? "Creating..." : "+ Create account"}
            </button>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              {accounts?.map((account) => (
                <div
                  key={account.id}
                  className="bg-white border border-gray-200 rounded-xl p-6"
                >
                  <div className="flex justify-between items-center">
                    <h3 className="font-semibold text-lg">
                      {account.currency} account
                    </h3>

                    <span
                      className={`px-3 py-1 rounded-full text-xs capitalize ${
                        account.status === "verified"
                          ? "bg-green-100 text-green-700"
                          : ["frozen", "closed"].includes(account.status)
                          ? "bg-red-100 text-red-700"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {account.status.replace(/_/g, " ")}
                    </span>
                  </div>

                  <p className="text-gray-500 text-sm mt-3">
                    Ledger balance
                  </p>

                  <p className="text-3xl font-semibold mt-2">
                    {formatCAD(account.balance_cents)}
                  </p>

                  <p className="text-xs text-gray-400 mt-5 break-all">
                    {account.id}
                  </p>

                  <AccountRestrictions account={account} />
                </div>
              ))}
            </div>

            {!loading && accounts?.length === 0 && (
              <p className="text-sm text-gray-500 mt-6">
                Create your first financial account to get started.
              </p>
            )}
          </>
        ) : active === "Transactions" ? (
          <div className="space-y-6">
            <TransactionForms
              token={token}
              accounts={accounts ?? []}
              onSuccess={refreshAccounts}
            />

            <TransactionHistory
              token={token}
              refresh={refresh}
            />
          </div>
        ) : active === "Verification" ? (
          <VerificationPanel
            token={token}
            onRefresh={refreshAccounts}
          />
        ) : (
          <section className="bg-white border border-gray-200 rounded-xl p-10">
            <h3 className="text-xl font-medium">
              {active}
            </h3>

            <p className="text-gray-500 mt-3">
              {sections[active]}
            </p>

            <p className="text-sm text-gray-400 mt-8">
              This module is under development.
            </p>
          </section>
        )}
      </main>
    </div>
  );
}

// show the admin dashboard based on the user's role
export default function Home() {
  return (
    <AuthGate>
      {(token, role) =>
        role === "admin" ? (
          <AdminPanel token={token} />
        ) : (
          <Dashboard token={token} />
        )
      }
    </AuthGate>
  );
}