"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiFetch, formatBdt, getToken, type BookingDetail } from "@/lib/api";

export default function BookingsPage() {
  const [bookings, setBookings] = useState<BookingDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState("");
  const [busyId, setBusyId] = useState("");

  const load = useCallback(async () => {
    if (!getToken()) {
      setLoading(false);
      return;
    }
    const res = await apiFetch<{ bookings: BookingDetail[] }>("/bookings/");
    if (res.ok) setBookings(res.data.bookings);
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
    const h = () => load();
    window.addEventListener("auth-changed", h);
    return () => window.removeEventListener("auth-changed", h);
  }, [load]);

  async function cancelSeat(bookingId: string, label: string) {
    setBusyId(`${bookingId}:${label}`);
    setMsg("");
    const res = await apiFetch<{ result?: { total_refund_poisha: number }; error?: string }>(
      `/bookings/${bookingId}/cancel/`,
      { method: "POST", body: JSON.stringify({ seats: [label] }) }
    );
    setBusyId("");
    if (!res.ok) {
      setMsg(res.data.error ?? "Cancellation failed.");
      return;
    }
    setMsg(`Cancelled ${label}. Refunded BDT ${formatBdt(res.data.result?.total_refund_poisha ?? 0)}.`);
    load();
  }

  if (!getToken()) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-700">
        Please sign in to view your bookings and tickets.
      </div>
    );
  }

  if (loading) {
    return <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm">Loading bookings…</div>;
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold text-slate-900">My Bookings</h1>
      {msg && (
        <div role="status" className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-950">
          {msg}
        </div>
      )}
      {bookings.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600">
          No bookings yet.{" "}
          <Link href="/" className="font-semibold text-blue-700 underline">
            Browse seats
          </Link>
        </div>
      ) : (
        <div className="space-y-4">
          {bookings.map((b) => (
            <article key={b.id} className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">
                    {b.event_title} · {b.payment_ref}
                  </h2>
                  <p className="text-xs text-slate-600">
                    Payable: BDT {formatBdt(b.payable_poisha)} · Refunded: BDT {formatBdt(b.refunded_poisha)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-bold text-slate-800">{b.status}</span>
                  {b.status === "HELD" && (
                    <Link href={`/checkout/${b.id}`} className="rounded bg-blue-700 px-2.5 py-1 text-xs font-semibold text-white">
                      Resume Checkout
                    </Link>
                  )}
                </div>
              </div>

              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                {b.seats.map((s) => (
                  <div key={s.label} className="flex items-center justify-between rounded border border-slate-200 px-3 py-2 text-xs">
                    <div>
                      <span className="font-bold">{s.label}</span> ({s.section}) · {s.state}
                      <div className="text-slate-600">
                        Net: BDT {formatBdt(s.net_price_poisha)}
                        {s.refund_poisha > 0 ? ` · Refund: BDT ${formatBdt(s.refund_poisha)}` : ""}
                      </div>
                    </div>
                    {s.state === "SOLD" && (b.status === "PAID" || b.status === "PARTIALLY_REFUNDED") && (
                      <button
                        type="button"
                        disabled={busyId === `${b.id}:${s.label}`}
                        onClick={() => cancelSeat(b.id, s.label)}
                        className="rounded border border-red-300 px-2 py-1 font-semibold text-red-800 hover:bg-red-50"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                ))}
              </div>

              {b.tickets.length > 0 && (
                <div className="mt-3 border-t border-slate-100 pt-2">
                  <p className="text-xs font-bold text-slate-700">Issued Tickets:</p>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {b.tickets.map((t) => (
                      <span key={t.id} className="rounded bg-emerald-50 px-2 py-1 font-mono text-[11px] font-semibold text-emerald-900">
                        {t.code}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
