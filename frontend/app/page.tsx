"use client";
import AuthGate from "./AuthGate";
import { useState } from "react";

const sections = {
  Overview: "Your financial activity at a glance.",
  Accounts: "Create and manage your financial accounts.",
  Transactions: "Monitor and review your money movements.",
  Operations: "Manage risk, compliance and reconciliation.",
  Sandbox: "Simulate transactions and test system reliability.",
};

type Section = keyof typeof sections;

function Dashboard() {
  const [active, setActive] = useState<Section>("Overview");

  return (
    <div className="min-h-screen bg-[#f5f6f3] text-[#202923] flex">

      {/* Sidebar */}
      <aside className="w-64 bg-white border-r border-gray-200 p-6 flex flex-col">
        <h1 className="text-2xl font-semibold tracking-tight">
          LedgerFlow
        </h1>

        <p className="text-sm text-gray-500 mt-1">
          Financial sandbox
        </p>

        <nav className="mt-10 space-y-2">
          {(Object.keys(sections) as Section[]).map((section) => (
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
          ))}
        </nav>

        <div className="mt-auto pt-8 text-xs text-gray-500">
          Development environment
        </div>
      </aside>

      {/* Main workspace */}
      <main className="flex-1 p-10">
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

        {active === "Overview" ? (
          <>
            <div className="bg-[#204a39] text-white rounded-2xl p-8">
              <p className="text-green-100 text-sm">
                Total available balance
              </p>

              <h3 className="text-5xl font-semibold mt-4">
                —
              </h3>

              <p className="text-green-100 mt-4 text-sm">
                No financial accounts created yet
              </p>
            </div>

            <div className="grid grid-cols-3 gap-5 mt-6">
              {[
                "Financial accounts",
                "Transactions",
                "Risk assessments",
              ].map((label) => (
                <div
                  key={label}
                  className="bg-white border border-gray-200 rounded-xl p-6"
                >
                  <p className="text-sm text-gray-500">
                    {label}
                  </p>

                  <p className="text-3xl font-semibold mt-3">
                    —
                  </p>

                  <p className="text-xs text-gray-400 mt-2">
                    Awaiting data
                  </p>
                </div>
              ))}
            </div>

            <section className="mt-8 bg-white border border-gray-200 rounded-xl p-6">
              <h3 className="text-lg font-medium">
                Recent activity
              </h3>

              <p className="text-gray-400 text-sm py-12 text-center">
                No transactions to display
              </p>
            </section>
          </>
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
export default function Home() {
  return (
    <AuthGate>
      <Dashboard />
    </AuthGate>
  );
}