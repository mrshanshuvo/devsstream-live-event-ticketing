"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { apiFetch, formatBdt, type BookingDetail } from "@/lib/api";

export default function CheckoutPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const [booking, setBooking] = useState<BookingDetail | null>(null);
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");

  const loadBooking = useCallback(async () => {
    const res = await apiFetch<{ booking?: BookingDetail; error?: string }>(`/bookings/${params.id}/`);
    if (!res.ok || !res.data.booking) {
      setError(res.data.error ?? "Booking not found (sign in with the owning account).");
      return;
    }
    const b = res.data.booking;
    setBooking(b);
    const serverMs = new Date(b.server_time).getTime();
    setClockOffsetMs(serverMs - Date.now());
  }, [params.id]);

  useEffect(() => {
    loadBooking();
  }, [loadBooking]);

  // Countdown always follows server clock offset and survives refresh
  useEffect(() => {
    if (!booking || booking.status !== "HELD") {
      setSecondsLeft(null);
      return;
    }
    const tick = () => {
      const serverNow = Date.now() + clockOffsetMs;
      const expMs = new Date(booking.expires_at).getTime();
      const left = Math.max(0, Math.floor((expMs - serverNow) / 1000));
      setSecondsLeft(left);
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [booking, clockOffsetMs]);

  async function pay(mode: "succeed" | "fail" | "duplicate" | "late") {
    if (!booking) return;
    setBusy(true);
    setStatusMsg("");
    const res = await apiFetch<{ note?: string; error?: string }>("/payments/fake-pay/", {
      method: "POST",
      body: JSON.stringify({ payment_ref: booking.payment_ref, mode, skip_wait: mode === "late" }),
    });
    setBusy(false);
    if (!res.ok) {
      setStatusMsg(res.data.error ?? "Payment request failed.");
      return;
    }
    setStatusMsg(res.data.note ?? `Gateway mode '${mode}' executed.`);
    await loadBooking();
  }

  if (error) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-900">
        <p className="font-semibold">{error}</p>
        <Link href="/" className="mt-3 inline-block rounded bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white">
          Back to Seat Map
        </Link>
      </div>
    );
  }

  if (!booking) {
    return <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm">Loading checkout…</div>;
  }

  const expired = booking.status === "EXPIRED" || (booking.status === "HELD" && secondsLeft === 0);
  const mins = secondsLeft !== null ? Math.floor(secondsLeft / 60) : 0;
  const secs = secondsLeft !== null ? secondsLeft % 60 : 0;

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h1 className="text-xl font-bold text-slate-900">Checkout · {booking.payment_ref}</h1>
            <p className="text-sm text-slate-600">{booking.event_title}</p>
          </div>
          <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-bold text-slate-800">
            Status: {booking.status}
          </span>
        </div>

        {booking.status === "HELD" && secondsLeft !== null && !expired && (
          <div className="mt-4 rounded-lg bg-blue-50 p-3 text-sm font-semibold text-blue-950">
            Hold expires in {String(mins).padStart(2, "0")}:{String(secs).padStart(2, "0")} (server time)
          </div>
        )}

        {expired && (
          <div role="alert" className="mt-4 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
            <p className="font-bold">Your hold has expired.</p>
            <p className="mt-1">Those seats have been released back to the seat map. Please pick seats again to create a new hold.</p>
            <Link href="/" className="mt-3 inline-block rounded bg-blue-700 px-3 py-1.5 text-xs font-semibold text-white">
              Return to Seat Map
            </Link>
          </div>
        )}

        {booking.status === "NEEDS_REFUND" && (
          <div role="alert" className="mt-4 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
            Your payment arrived after your hold expired and another customer already purchased these seats. Your payment has been safely recorded and flagged for refund.
          </div>
        )}

        <div className="mt-4 border-t border-slate-200 pt-4">
          <h2 className="text-sm font-bold text-slate-900">Price Breakdown (Locked at Hold Time)</h2>
          <dl className="mt-2 space-y-1.5 text-sm">
            <div className="flex justify-between">
              <dt className="text-slate-600">Seats ({booking.seats.map((s) => s.label).join(", ")})</dt>
              <dd>BDT {formatBdt(booking.gross_poisha)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Early bird</dt>
              <dd className="text-emerald-800">- BDT {formatBdt(booking.early_bird_poisha)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Discount {booking.discount_code ? `(${booking.discount_code})` : ""}</dt>
              <dd className="text-emerald-800">- BDT {formatBdt(booking.discount_poisha)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Service fee</dt>
              <dd>BDT {formatBdt(booking.service_fee_poisha)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">VAT (5%)</dt>
              <dd>BDT {formatBdt(booking.vat_poisha)}</dd>
            </div>
            <div className="flex justify-between border-t border-slate-200 pt-2 text-base font-bold">
              <dt>Payable</dt>
              <dd>BDT {formatBdt(booking.payable_poisha)}</dd>
            </div>
          </dl>
        </div>

        {/* Fake Payment Gateway (Appendix C) */}
        <div className="mt-6 border-t border-slate-200 pt-4">
          <h2 className="text-sm font-bold text-slate-900">Fake Payment Gateway (Webhook Simulator)</h2>
          <p className="mt-1 text-xs text-slate-600">
            Booking becomes PAID only after the HMAC-signed webhook is verified on the server.
          </p>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => pay("succeed")}
              className="rounded-lg bg-emerald-700 px-3 py-2 text-xs font-bold text-white hover:bg-emerald-800 disabled:opacity-50"
            >
              Succeed
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => pay("fail")}
              className="rounded-lg bg-red-700 px-3 py-2 text-xs font-bold text-white hover:bg-red-800 disabled:opacity-50"
            >
              Fail
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => pay("duplicate")}
              className="rounded-lg bg-blue-700 px-3 py-2 text-xs font-bold text-white hover:bg-blue-800 disabled:opacity-50"
            >
              Succeed (send webhook twice)
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => pay("late")}
              className="rounded-lg bg-amber-700 px-3 py-2 text-xs font-bold text-white hover:bg-amber-800 disabled:opacity-50"
            >
              Succeed after 9 min (skip wait)
            </button>
          </div>
          {statusMsg && <p className="mt-3 text-xs font-semibold text-slate-800">{statusMsg}</p>}
        </div>

        {(booking.status === "PAID" || booking.status === "PARTIALLY_REFUNDED") && (
          <div className="mt-5 flex justify-end">
            <button
              type="button"
              onClick={() => router.push("/bookings")}
              className="rounded bg-slate-900 px-4 py-2 text-xs font-semibold text-white"
            >
              View Tickets &amp; Bookings →
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
