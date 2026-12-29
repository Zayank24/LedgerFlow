// use the local backend if no api url is configured
const API_URL =
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8001";

// structure of a financial account coming from the backend
export type Account = {
  id: string;
  currency: string;
  status: string;
  balance_cents: number;
  created_at: string;
  permissions?: {
    allow_deposit: boolean;
    allow_transfer: boolean;
    allow_withdraw: boolean;
    max_deposit_cents: number | null;
    max_transfer_cents: number | null;
    max_withdraw_cents: number | null;
    daily_volume_cap_cents: number | null;
  };
};

// keep the status code and error details so the frontend
// knows why a request failed
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, detail: unknown) {
    super(
      status === 401
        ? "Session expired. Please sign in again."
        : typeof detail === "string"
        ? detail
        : status === 422
        ? "Invalid request. Check your input."
        : `Request failed (${status})`
    );

    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

// reusable api request function for all protected endpoints
export async function apiRequest<T>(
  path: string,
  token: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers);

  // pass the jwt so the backend knows who is making the request
  headers.set("Authorization", `Bearer ${token}`);

  if (options.body) {
    headers.set("Content-Type", "application/json");
  }

  // disable caching so balances are always fetched from the backend
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  // pass the actual status code instead of throwing a generic error
  if (!response.ok) {
    const data = await response.json().catch(() => null);

    throw new ApiError(response.status, data?.detail);
  }

  return response.json();
}

// money is stored in cents, convert it to dollars for the ui
export function formatCAD(cents: number) {
  return new Intl.NumberFormat("en-CA", {
    style: "currency",
    currency: "CAD",
  }).format(cents / 100);
}
// get the actual error message from the backend
export function riskReasonMessage(
  detail: unknown
): string | undefined {
  if (typeof detail === "string") {
    return detail;
  }

  if (
    typeof detail === "object" &&
    detail !== null &&
    "reason_message" in detail &&
    typeof detail.reason_message === "string"
  ) {
    return detail.reason_message;
  }

  return undefined;
}