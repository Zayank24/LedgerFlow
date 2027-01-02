"use client";

import { useEffect, useState } from "react";
import { apiRequest } from "./api";

type Audit = {
  id: string;
  actor_user_id: string | null;
  actor_email: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  metadata: unknown;
  created_at: string;
};

type AuditList = {
  items: Audit[];
  total: number;
  actions: string[];
  entity_types: string[];
};

type Filters = {
  q: string;
  action: string;
  entity_type: string;
  from_date: string;
  to_date: string;
  sort: string;
};

const empty: Filters = { q: "", action: "", entity_type: "", from_date: "", to_date: "", sort: "newest" };
const PAGE = 50;
const control = "rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm";
const button = "rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm disabled:opacity-50";

export default function AuditLogs({ token }: { token: string }) {
  const [source, setSource] = useState<"database" | "session">("database");
  const [draft, setDraft] = useState<Filters>(empty);
  const [filters, setFilters] = useState<Filters>(empty);
  const [rows, setRows] = useState<AuditList | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // filter and paginate on the server so search covers the full audit history
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    Object.entries(filters).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });

    apiRequest<AuditList>(`${source === "database" ? "/admin/reporting/audit-logs" : "/reconciliation/audit-events"}?${params}`, token, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) {
          setRows(data);
          setError("");
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setRows(null);
          setError(err instanceof Error ? err.message : "Unable to load audit logs.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [token, filters, offset, refresh, source]);

  function apply() {
    if (draft.from_date && draft.to_date && draft.from_date > draft.to_date) {
      setError("Start date must be before or equal to end date.");
      return;
    }
    setLoading(true);
    setOffset(0);
    setExpanded(null);
    setFilters({ ...draft, q: draft.q.trim() });
    setRefresh((v) => v + 1);
    setError("");
  }

  function reset() {
    setDraft({ ...empty });
    setFilters({ ...empty });
    setOffset(0);
    setExpanded(null);
    setLoading(true);
    setError("");
    setRefresh((v) => v + 1);
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Audit logs</h2>
          <p className="mt-1 text-sm text-gray-500">Read-only history of recorded administrative and system actions.</p>
        </div>
        <button className={button} disabled={loading} onClick={() => { setLoading(true); setRefresh((v) => v + 1); }}>Refresh logs</button>
      </header>
      <div className="flex flex-wrap items-center gap-2">
        {(["database", "session"] as const).map((value) => (
          <button key={value} aria-pressed={source === value} className={`${button} ${source === value ? "border-[#204a39] font-semibold text-[#204a39]" : ""}`} onClick={() => {
            if (source !== value) {
              setSource(value);
              setRows(null);
              reset();
            }
          }}>{value === "database" ? "Database audit history" : "Engine session"}</button>
        ))}
      </div>
      {source === "session" && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">Reconciliation comparisons, simulated adjustments and sandbox events are process-local and reset on backend restart.</p>}
      <section className="rounded-xl border border-gray-200 bg-white p-6">
        <form onSubmit={(e) => { e.preventDefault(); apply(); }}>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            <label className="flex flex-col gap-2 text-sm xl:col-span-2">
              Search
              <input className={control} value={draft.q} maxLength={128} placeholder="Actor email, action, entity or transaction ID"
                onChange={(e) => setDraft((old) => ({ ...old, q: e.target.value }))} />
            </label>
            <label className="flex flex-col gap-2 text-sm">
              Action
              <select className={control} value={draft.action} onChange={(e) => setDraft((old) => ({ ...old, action: e.target.value }))}>
                <option value="">All actions</option>
                {rows?.actions.map((action) => <option key={action} value={action}>{action}</option>)}
              </select>
            </label>
            <label className="flex flex-col gap-2 text-sm">
              Entity type
              <select className={control} value={draft.entity_type} onChange={(e) => setDraft((old) => ({ ...old, entity_type: e.target.value }))}>
                <option value="">All entities</option>
                {rows?.entity_types.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
            </label>
            <label className="flex flex-col gap-2 text-sm">
              From date (UTC)
              <input type="date" className={control} value={draft.from_date} onChange={(e) => setDraft((old) => ({ ...old, from_date: e.target.value }))} />
            </label>
            <label className="flex flex-col gap-2 text-sm">
              To date (UTC)
              <input type="date" className={control} value={draft.to_date} onChange={(e) => setDraft((old) => ({ ...old, to_date: e.target.value }))} />
            </label>
            <label className="flex flex-col gap-2 text-sm">
              Sort
              <select className={control} value={draft.sort} onChange={(e) => setDraft((old) => ({ ...old, sort: e.target.value }))}>
                <option value="newest">Newest first</option><option value="oldest">Oldest first</option>
              </select>
            </label>
            <div className="flex items-end gap-2">
              <button type="submit" className="rounded-lg bg-[#204a39] px-5 py-2 text-sm text-white">Search</button>
              <button type="button" className={button} onClick={reset}>Reset</button>
            </div>
          </div>
        </form>

        {error && <p role="alert" className="mt-5 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
        {loading ? <p className="py-12 text-center text-gray-500">Loading audit history...</p> : rows?.items.length ? (
          <div className="mt-6 overflow-x-auto">
            <table className="w-full min-w-[740px] text-left text-sm">
              <thead className="border-b border-gray-200 text-xs text-gray-500">
                <tr><th className="py-3">Time</th><th>Actor</th><th>Action</th><th>Entity</th><th></th></tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {rows.items.map((item) => (
                  <AuditRow key={item.id} item={item} expanded={expanded === item.id} onToggle={() => setExpanded((value) => value === item.id ? null : item.id)} />
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="py-12 text-center text-gray-500">{error ? "Unable to load audit history." : "No matching audit events found."}</p>
        )}

        {!loading && rows && (
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 text-sm text-gray-500">
            <p>{rows.items.length ? offset + 1 : 0}-{Math.min(offset + rows.items.length, rows.total)} of {rows.total} events</p>
            <div className="flex gap-2">
              <button className={button} disabled={offset === 0} onClick={() => { setExpanded(null); setLoading(true); setOffset((v) => Math.max(0, v - PAGE)); }}>Previous</button>
              <button className={button} disabled={offset + PAGE >= rows.total} onClick={() => { setExpanded(null); setLoading(true); setOffset((v) => v + PAGE); }}>Next</button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function AuditRow({ item, expanded, onToggle }: { item: Audit; expanded: boolean; onToggle: () => void }) {
  return (
    <>
      <tr>
        <td className="py-4 pr-4 text-xs text-gray-500">{new Date(item.created_at).toLocaleString()}</td>
        <td className="pr-4 break-all">{item.actor_email ?? (item.actor_user_id ? "Unknown user" : "System")}</td>
        <td className="pr-4 font-medium">{item.action}</td>
        <td className="pr-4">
          <p className="capitalize">{item.entity_type}</p>
          <p className="mt-1 break-all text-xs text-gray-500">{item.entity_id}</p>
        </td>
        <td className="text-right"><button className={button} aria-expanded={expanded} onClick={onToggle}>{expanded ? "Hide" : "Details"}</button></td>
      </tr>
      {expanded && (
        <tr>
          <td colSpan={5} className="bg-gray-50 p-4">
            <p className="text-xs text-gray-500 break-all">Event: {item.id}</p>
            {item.actor_user_id && <p className="mt-1 text-xs text-gray-500 break-all">Actor ID: {item.actor_user_id}</p>}
            <pre className="mt-3 max-h-72 overflow-auto rounded-lg border border-gray-200 bg-white p-4 text-xs whitespace-pre-wrap break-all">{JSON.stringify(item.metadata, null, 2)}</pre>
          </td>
        </tr>
      )}
    </>
  );
}
