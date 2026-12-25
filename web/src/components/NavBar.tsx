"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiFetch, clearAuth, getStoredUser, saveAuth, type UserInfo } from "@/lib/api";

export function NavBar() {
  const [user, setUser] = useState<UserInfo | null>(null);
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const signInBtnRef = useRef<HTMLButtonElement | null>(null);
  const emailInputRef = useRef<HTMLInputElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setUser(getStoredUser());
    const handler = () => setUser(getStoredUser());
    window.addEventListener("auth-changed", handler);
    return () => window.removeEventListener("auth-changed", handler);
  }, []);

  useEffect(() => {
    if (!open) return;
    emailInputRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        signInBtnRef.current?.focus();
        return;
      }
      if (e.key === "Tab" && dialogRef.current) {
        const focusable = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        );
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!first || !last) return;
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  function closeModal() {
    setOpen(false);
    signInBtnRef.current?.focus();
  }

  async function submitAuth(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    const path = mode === "login" ? "/auth/login/" : "/auth/register/";
    const res = await apiFetch<{ access?: string; user?: UserInfo; error?: string }>(path, {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    if (!res.ok || !res.data.access || !res.data.user) {
      setErr(res.data.error ?? "Authentication failed.");
      return;
    }
    saveAuth(res.data.access, res.data.user);
    setUser(res.data.user);
    setOpen(false);
    setPassword("");
    window.dispatchEvent(new Event("auth-changed"));
  }

  function logout() {
    clearAuth();
    setUser(null);
    window.dispatchEvent(new Event("auth-changed"));
  }

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-3 py-3 sm:px-6">
        <Link href="/" className="text-base font-bold text-slate-900 sm:text-lg">
          StagePass Live
        </Link>

        <nav aria-label="Primary" className="flex flex-wrap items-center gap-2 text-sm">
          <Link href="/" className="rounded px-2 py-1 font-medium text-slate-700 hover:bg-slate-100">
            Seat Map
          </Link>
          <Link href="/bookings" className="rounded px-2 py-1 font-medium text-slate-700 hover:bg-slate-100">
            My Bookings
          </Link>
          <Link href="/organizer" className="rounded px-2 py-1 font-medium text-slate-700 hover:bg-slate-100">
            Organizer
          </Link>

          {user ? (
            <div className="flex items-center gap-2">
              <span className="hidden rounded bg-slate-100 px-2 py-1 text-xs font-medium text-slate-700 sm:inline">
                {user.email} ({user.role})
              </span>
              <button
                type="button"
                onClick={logout}
                className="rounded border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-800 hover:bg-slate-100"
              >
                Sign out
              </button>
            </div>
          ) : (
            <button
              ref={signInBtnRef}
              type="button"
              onClick={() => setOpen(true)}
              className="rounded bg-blue-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-800"
            >
              Sign in
            </button>
          )}
        </nav>
      </div>

      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Account sign in"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeModal();
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <div ref={dialogRef} className="w-full max-w-sm rounded-xl bg-white p-5 shadow-xl">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-lg font-bold text-slate-900">
                {mode === "login" ? "Sign in" : "Create account"}
              </h2>
              <button
                type="button"
                onClick={closeModal}
                className="rounded px-2 py-1 text-sm text-slate-600 hover:bg-slate-100"
              >
                Close
              </button>
            </div>
            <form onSubmit={submitAuth} className="space-y-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700">Email</label>
                <input
                  ref={emailInputRef}
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
                  placeholder="customer@example.com"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700">Password</label>
                <input
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              {err && <p className="text-xs font-medium text-red-700">{err}</p>}
              <button
                type="submit"
                className="w-full rounded bg-blue-700 py-2 text-sm font-semibold text-white hover:bg-blue-800"
              >
                {mode === "login" ? "Sign in" : "Register"}
              </button>
            </form>
            <p className="mt-3 text-center text-xs text-slate-600">
              {mode === "login" ? "Need an account?" : "Already have an account?"}{" "}
              <button
                type="button"
                onClick={() => {
                  setMode(mode === "login" ? "register" : "login");
                  setErr("");
                }}
                className="font-semibold text-blue-700 underline"
              >
                {mode === "login" ? "Register" : "Sign in"}
              </button>
            </p>
          </div>
        </div>
      )}
    </header>
  );
}
