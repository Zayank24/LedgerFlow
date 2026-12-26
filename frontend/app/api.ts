/*
 * Shared API client for the LedgerFlow dashboard.
 *
 * Main use: centralize the API base URL, bearer authentication, error handling,
 * and CAD formatting. Used by the auth gate and every dashboard component.
 * Its API contract corresponds to the routers registered in backend/main.py.
 */

const API_URL =
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8001";

// account fields used by the dashboard and transaction forms
export type Account = {
  id: string;
  currency: string;
  status: string;
  balance_cents: number;
  created_at: string;
};

// send an authenticated API request and normalize common failures
export async function apiRequest<T>(
  path: string,
  token: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers);

  headers.set("Authorization", `Bearer ${token}`);

  if (options.body) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  // Every authenticated page uses the same 401 behavior to end stale sessions consistently.
  if (response.status === 401) {
    throw new Error("Session expired. Please sign in again.");
  }

  if (!response.ok) {
    const data = await response.json().catch(() => null);

    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : "Request failed"
    );
  }

  return response.json();
}

// format integer-cent balances using Canadian currency rules
export function formatCAD(cents: number) {
  return new Intl.NumberFormat("en-CA", {
    style: "currency",
    currency: "CAD",
  }).format(cents / 100);
}