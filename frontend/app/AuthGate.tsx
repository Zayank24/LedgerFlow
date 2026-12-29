"use client";

/*
 * Authentication boundary for the LedgerFlow frontend.
 *
 * Main use: display login/registration UI and expose an authenticated JWT to
 * the dashboard child. Used by frontend/app/page.tsx and depends on the
 * /auth/register, /auth/login, and /auth/me backend routes in backend/auth.py.
 */

import { useState } from "react";
import type { FormEvent, ReactNode } from "react";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8001";

type User = {
  id: string;
  email: string;
  role: string;
};

// require a valid session before displaying the application
export default function AuthGate({
  children,
}: {
  children: (token: string, role: string) => ReactNode;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [session, setSession] = useState<{
    user: User;
    token: string;
  } | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // register first when needed, then sign in and load the user profile
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError("");
    setLoading(true);

    try {
      // Registration is optional: login-only mode skips this step and uses the existing account.
      if (mode === "register") {
        const registration = await fetch(
          `${API_URL}/auth/register`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email, password }),
          }
        );

        if (!registration.ok) {
          const data = await registration.json();
          throw new Error(
            typeof data.detail === "string"
              ? data.detail
              : "Registration failed"
          );
        }
      }

      const login = await fetch(`${API_URL}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });

      if (!login.ok) {
        throw new Error("Invalid email or password");
      }

      const data = await login.json();

      // Verify the token before entering the dashboard instead of trusting the login response alone.
      const profile = await fetch(`${API_URL}/auth/me`, {
        headers: {
          Authorization: `Bearer ${data.access_token}`,
        },
      });

      if (!profile.ok) {
        throw new Error("Unable to verify account");
      }

      const user = await profile.json();

      setSession({
        user,
        token: data.access_token,
      });

      setPassword("");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Something went wrong"
      );
    } finally {
      setLoading(false);
    }
  }

  if (session) {
    return (
      <>
        <header className="flex items-center justify-end gap-4 border-b bg-white px-6 py-3 text-sm text-gray-800">
          <span>{session.user.email}</span>
          <button
            className="rounded-lg border px-4 py-2"
            onClick={() => {
              setSession(null);
              setPassword("");
              setMode("login");
            }}
          >
            Sign out
          </button>
        </header>

        {children(session.token, session.user.role)}
      </>
    );
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#f4f5f2] p-6 text-[#24382b]">
      <section className="w-full max-w-md rounded-2xl border border-gray-200 bg-white p-10 shadow-sm">
        <h1 className="text-3xl font-bold">LedgerFlow</h1>

        <p className="mt-2 text-sm text-gray-500">
          Financial sandbox
        </p>

        <h2 className="mb-6 mt-10 text-xl font-semibold">
          {mode === "login"
            ? "Welcome back"
            : "Create your account"}
        </h2>

        <form onSubmit={submit} className="space-y-5">
          <label className="block text-sm font-medium">
            Email
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="mt-2 w-full rounded-lg border p-3"
            />
          </label>

          <label className="block text-sm font-medium">
            Password
            <input
              type="password"
              required
              minLength={12}
              maxLength={128}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-2 w-full rounded-lg border p-3"
            />
          </label>

          {error && (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          )}

          <button
            disabled={loading}
            className="w-full rounded-lg bg-[#294937] p-3 font-medium text-white disabled:opacity-50"
          >
            {loading
              ? "Please wait..."
              : mode === "login"
              ? "Sign in"
              : "Create account"}
          </button>
        </form>

        <button
          disabled={loading}
          onClick={() => {
            setMode(mode === "login" ? "register" : "login");
            setError("");
          }}
          className="mt-6 w-full text-center text-sm underline"
        >
          {mode === "login"
            ? "New to LedgerFlow? Create an account"
            : "Already registered? Sign in"}
        </button>
      </section>
    </main>
  );
}