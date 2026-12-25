"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, formatBdt, getStoredUser, type EventSummary } from "@/lib/api";

type DayRow = { date: string; bookings: number; revenue_poisha: number; refunded_poisha: number };
type RevenueData = {
  total_bookings: number;
  total_revenue_poisha: number;
  total_refunds_poisha: number;
  days: DayRow[];
};
type SectionOcc = {
  section: string;
  capacity: number;
  seats_sold: number;
  occupancy_pct: number;
  refunds_paid_poisha: number;
};
type BookingRow = {
  id: string;
  payment_ref: string;
  customer_email: string;
  status: string;
  payable_poisha: number;
  held_at: string;
  seats: string[];
};

export default function OrganizerPage() {
  const [events, setEvents] = useState<EventSummary[]>([]);
  const [eventId, setEventId] = useState<number | null>(null);
  const [revenue, setRevenue] = useState<RevenueData | null>(null);
  const [occ, setOcc] = useState<SectionOcc[]>([]);
  const [rows, setRows] = useState<BookingRow[]>([]);
  const [nextCursor, setNextCursor] = useState<{ held_at: string; id: string } | null>(null);
  const [emailFilter, setEmailFilter] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const u = getStoredUser();
    if (!u || u.role !== "organizer") {
      setError("Sign in as an organizer account to view reports.");
      return;
    }
    setError("");
    (async () => {
      const res = await apiFetch<{ events: EventSummary[] }>("/events/?mine=true");
      if (res.ok && res.data.events.length) {
        setEvents(res.data.events);
        setEventId(res.data.events[0]!.id);
      }
    })();
  }, []);

  const loadReports = useCallback(async (eid: number) => {
    const [r1, r2, r3] = await Promise.all([
      apiFetch<RevenueData>(`/reports/events/${eid}/revenue/?start=2026-12-01&end=2027-01-15`),
      apiFetch<{ sections: SectionOcc[] }>(`/reports/events/${eid}/occupancy/`),
      apiFetch<{ results: BookingRow[]; next_cursor: { held_at: string; id: string } | null }>(
        `/reports/events/${eid}/bookings/?limit=20&email=${encodeURIComponent(emailFilter)}`
      ),
    ]);
    if (r1.ok) setRevenue(r1.data);
    if (r2.ok) setOcc(r2.data.sections);
    if (r3.ok) {
      setRows(r3.data.results);
      setNextCursor(r3.data.next_cursor);
    }
  }, [emailFilter]);

  useEffect(() => {
    if (eventId) loadReports(eventId);
  }, [eventId, loadReports]);

  async function loadMore() {
    if (!eventId || !nextCursor) return;
    const res = await apiFetch<{ results: BookingRow[]; next_cursor: { held_at: string; id: string } | null }>(
      `/reports/events/${eventId}/bookings/?limit=20&email=${encodeURIComponent(emailFilter)}&cursor_held_at=${encodeURIComponent(nextCursor.held_at)}&cursor_id=${encodeURIComponent(nextCursor.id)}`
    );
    if (res.ok) {
      setRows((p) => [...p, ...res.data.results]);
      setNextCursor(res.data.next_cursor);
    }
  }

  if (error) {
    return <div className="rounded-xl border border-amber-300 bg-amber-50 p-6 text-sm font-medium text-amber-950">{error}</div>;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-bold text-slate-900">Organizer Dashboard</h1>
        <select
          value={eventId ?? ""}
          onChange={(e) => setEventId(Number(e.target.value))}
          className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm"
        >
          {events.map((e) => (
            <option key={e.id} value={e.id}>
              {e.title}
            </option>
          ))}
        </select>
      </div>

      {revenue && (
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <p className="text-xs font-semibold text-slate-500">Total Paid Bookings</p>
            <p className="mt-1 text-2xl font-bold">{revenue.total_bookings.toLocaleString()}</p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <p className="text-xs font-semibold text-slate-500">Total Revenue (Asia/Dhaka)</p>
            <p className="mt-1 text-2xl font-bold">BDT {formatBdt(revenue.total_revenue_poisha)}</p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <p className="text-xs font-semibold text-slate-500">Refunds Paid</p>
            <p className="mt-1 text-2xl font-bold">BDT {formatBdt(revenue.total_refunds_poisha)}</p>
          </div>
        </div>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-sm font-bold text-slate-900">Section Occupancy &amp; Refunds</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                <th className="py-2 pr-3">Section</th>
                <th className="py-2 pr-3">Sold / Capacity</th>
                <th className="py-2 pr-3">Occupancy</th>
                <th className="py-2">Refunds Paid</th>
              </tr>
            </thead>
            <tbody>
              {occ.map((s) => (
                <tr key={s.section} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-semibold">{s.section}</td>
                  <td className="py-2 pr-3">
                    {s.seats_sold} / {s.capacity}
                  </td>
                  <td className="py-2 pr-3 font-semibold">{s.occupancy_pct.toFixed(2)}%</td>
                  <td className="py-2">BDT {formatBdt(s.refunds_paid_poisha)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {revenue && (
        <section className="rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="mb-3 text-sm font-bold text-slate-900">Revenue per Business Day (Asia/Dhaka)</h2>
          <div className="max-h-64 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="py-1.5 pr-3">Date</th>
                  <th className="py-1.5 pr-3">Bookings</th>
                  <th className="py-1.5">Revenue</th>
                </tr>
              </thead>
              <tbody>
                {revenue.days.map((d) => (
                  <tr key={d.date} className="border-b border-slate-100">
                    <td className="py-1.5 pr-3 font-mono">{d.date}</td>
                    <td className="py-1.5 pr-3">{d.bookings}</td>
                    <td className="py-1.5">BDT {formatBdt(d.revenue_poisha)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900">Bookings (Keyset Paginated)</h2>
          <input
            type="search"
            value={emailFilter}
            onChange={(e) => setEmailFilter(e.target.value)}
            placeholder="Filter by email prefix…"
            className="rounded border border-slate-300 px-3 py-1.5 text-xs"
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                <th className="py-2 pr-3">Ref</th>
                <th className="py-2 pr-3">Email</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Seats</th>
                <th className="py-2">Payable</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-mono">{r.payment_ref}</td>
                  <td className="py-2 pr-3">{r.customer_email}</td>
                  <td className="py-2 pr-3">{r.status}</td>
                  <td className="py-2 pr-3">{r.seats.join(", ")}</td>
                  <td className="py-2">BDT {formatBdt(r.payable_poisha)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {nextCursor && (
          <button
            type="button"
            onClick={loadMore}
            className="mt-3 rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold hover:bg-slate-50"
          >
            Load more
          </button>
        )}
      </section>
    </div>
  );
}
