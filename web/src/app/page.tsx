"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  WS_URL,
  apiFetch,
  formatBdt,
  getToken,
  type EventSummary,
  type PriceBreakdown,
  type SeatItem,
  type SectionInfo,
} from "@/lib/api";

type SeatMapResponse = {
  event: EventSummary;
  server_time: string;
  sections: SectionInfo[];
  seats: SeatItem[];
};

type Violation = { rule: string; seats: string[]; message: string };

export default function SeatMapPage() {
  const router = useRouter();
  const [events, setEvents] = useState<EventSummary[]>([]);
  const [eventId, setEventId] = useState<number | null>(null);
  const [eventInfo, setEventInfo] = useState<EventSummary | null>(null);
  const [sections, setSections] = useState<SectionInfo[]>([]);
  const [seats, setSeats] = useState<SeatItem[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [coupon, setCoupon] = useState("");
  const [preview, setPreview] = useState<PriceBreakdown | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [wsState, setWsState] = useState<"connecting" | "live" | "reconnecting">("connecting");
  const [conflictMsg, setConflictMsg] = useState("");
  const [violations, setViolations] = useState<Violation[]>([]);
  const [holding, setHolding] = useState(false);

  const lastSeqRef = useRef<number>(0);
  const idemKeyRef = useRef<string>("");

  const loadSeatMap = useCallback(async (eid: number) => {
    setError("");
    const res = await apiFetch<SeatMapResponse>(`/events/${eid}/seats/`);
    if (!res.ok) {
      setError("Could not load seat map. Please retry.");
      setLoading(false);
      return;
    }
    setEventInfo(res.data.event);
    setSections(res.data.sections);
    setSeats(res.data.seats);
    lastSeqRef.current = res.data.event.version;
    setLoading(false);
  }, []);

  // Load event list once
  useEffect(() => {
    (async () => {
      const res = await apiFetch<{ events: EventSummary[] }>("/events/");
      if (!res.ok) {
        setError("Failed to load events.");
        setLoading(false);
        return;
      }
      setEvents(res.data.events);
      const first = res.data.events[0];
      if (first) {
        setEventId(first.id);
      } else {
        setLoading(false);
      }
    })();
  }, []);

  // Load seats + connect WebSocket with D6 seq catch-up
  useEffect(() => {
    if (!eventId) return;
    setLoading(true);
    loadSeatMap(eventId);

    let ws: WebSocket | null = null;
    let closedByUs = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const applyUpdate = (msg: { type?: string; seq?: number; seats?: string[]; events?: Array<{ type: string; seq: number; seats: string[] }> }) => {
      if (msg.type === "catchup" && Array.isArray(msg.events)) {
        for (const ev of msg.events) applyUpdate(ev);
        return;
      }
      if (typeof msg.seq === "number") {
        if (msg.seq > lastSeqRef.current + 1) {
          // Sequence gap detected (D6) -> request full authoritative snapshot without reload.
          loadSeatMap(eventId);
          return;
        }
        lastSeqRef.current = Math.max(lastSeqRef.current, msg.seq);
      }
      if (!msg.seats?.length) return;
      const changed = new Set(msg.seats.map((s) => s.toUpperCase()));
      const newState: SeatItem["state"] =
        msg.type === "SEATS_SOLD" ? "SOLD" : msg.type === "SEATS_HELD" ? "HELD" : "FREE";

      setSeats((prev) =>
        prev.map((s) => (changed.has(s.label.toUpperCase()) ? { ...s, state: newState, mine: false } : s))
      );

      if (newState !== "FREE") {
        setSelected((prev) => {
          const stolen = prev.filter((lbl) => changed.has(lbl));
          if (stolen.length) {
            setConflictMsg(`Seat(s) ${stolen.join(", ")} were just taken by someone else. Your remaining selection is kept.`);
            return prev.filter((lbl) => !changed.has(lbl));
          }
          return prev;
        });
      }
    };

    const connect = () => {
      setWsState((prev) => (prev === "live" ? "reconnecting" : "connecting"));
      const token = getToken();
      const qs = token ? `?token=${encodeURIComponent(token)}` : "";
      ws = new WebSocket(`${WS_URL}/ws/events/${eventId}/seats/${qs}`);

      ws.onopen = () => {
        setWsState("live");
        // D6 catch-up request on reconnect
        ws?.send(JSON.stringify({ type: "sync", last_seq: lastSeqRef.current }));
        loadSeatMap(eventId);
      };
      ws.onmessage = (ev) => {
        try {
          applyUpdate(JSON.parse(String(ev.data)));
        } catch {
          // ignore malformed frames
        }
      };
      ws.onclose = () => {
        if (closedByUs) return;
        setWsState("reconnecting");
        retryTimer = setTimeout(connect, 1500);
      };
    };

    connect();
    return () => {
      closedByUs = true;
      if (retryTimer) clearTimeout(retryTimer);
      ws?.close();
    };
  }, [eventId, loadSeatMap]);

  // Live server-computed price preview whenever selection or coupon changes
  useEffect(() => {
    if (!eventId || selected.length === 0) {
      setPreview(null);
      return;
    }
    const timer = setTimeout(async () => {
      const res = await apiFetch<PriceBreakdown>(`/events/${eventId}/price-preview/`, {
        method: "POST",
        body: JSON.stringify({ seats: selected, coupon }),
      });
      if (res.ok) setPreview(res.data);
    }, 150);
    return () => clearTimeout(timer);
  }, [eventId, selected, coupon]);

  // Group seats by section -> row (fully data-driven!)
  const grouped = useMemo(() => {
    const bySec = new Map<string, Map<string, SeatItem[]>>();
    for (const sec of sections) {
      bySec.set(sec.name, new Map());
    }
    for (const s of seats) {
      if (!bySec.has(s.section)) bySec.set(s.section, new Map());
      const rows = bySec.get(s.section)!;
      if (!rows.has(s.row)) rows.set(s.row, []);
      rows.get(s.row)!.push(s);
    }
    return bySec;
  }, [sections, seats]);

  function toggleSeat(seat: SeatItem) {
    setViolations([]);
    setConflictMsg("");
    idemKeyRef.current = "";
    if (seat.state !== "FREE") return;
    setSelected((prev) =>
      prev.includes(seat.label) ? prev.filter((x) => x !== seat.label) : [...prev, seat.label]
    );
  }

  async function holdSelection() {
    if (!eventId || selected.length === 0) return;
    if (!getToken()) {
      setViolations([{ rule: "AUTH", seats: [], message: "Please sign in first using the button in the top bar." }]);
      return;
    }
    setHolding(true);
    setViolations([]);
    if (!idemKeyRef.current) {
      idemKeyRef.current = `hold-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    }
    const res = await apiFetch<{
      booking?: { id: string };
      violations?: Violation[];
      taken_seats?: string[];
    }>("/holds/", {
      method: "POST",
      headers: { "Idempotency-Key": idemKeyRef.current },
      body: JSON.stringify({ event_id: eventId, seats: selected, coupon }),
    });
    setHolding(false);
    if (res.ok && res.data.booking) {
      router.push(`/checkout/${res.data.booking.id}`);
      return;
    }
    if (res.status === 409 && res.data.taken_seats?.length) {
      const taken = new Set(res.data.taken_seats);
      setConflictMsg(`Already taken: ${res.data.taken_seats.join(", ")}. Your remaining selection is kept.`);
      setSelected((prev) => prev.filter((lbl) => !taken.has(lbl)));
      loadSeatMap(eventId);
    }
    setViolations(res.data.violations ?? [{ rule: "ERROR", seats: [], message: "Could not hold seats." }]);
    idemKeyRef.current = "";
  }

  if (loading) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600">
        Loading live seat map…
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-900">
        <p className="font-semibold">{error}</p>
        <button
          type="button"
          onClick={() => eventId && loadSeatMap(eventId)}
          className="mt-3 rounded bg-red-700 px-3 py-1.5 text-xs font-semibold text-white"
        >
          Retry
        </button>
      </div>
    );
  }

  if (!eventInfo) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600">
        No events available yet.
      </div>
    );
  }

  return (
    <div className="space-y-4 pb-32 lg:pb-6">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4">
        <div>
          <h1 className="text-xl font-bold text-slate-900">{eventInfo.title}</h1>
          <p className="text-sm text-slate-600">
            {eventInfo.venue} · {new Date(eventInfo.starts_at).toLocaleString("en-GB", { timeZone: "Asia/Dhaka" })} (Asia/Dhaka)
          </p>
          <p className="mt-1 text-xs text-slate-600">
            Max {eventInfo.max_seats_per_booking} seats per booking · Holds expire in {Math.round(eventInfo.hold_duration_seconds / 60)} min
          </p>
        </div>
        <div className="flex items-center gap-2">
          {events.length > 1 && (
            <select
              aria-label="Choose event"
              value={eventId ?? ""}
              onChange={(e) => {
                setSelected([]);
                setEventId(Number(e.target.value));
              }}
              className="rounded border border-slate-300 px-2 py-1 text-xs"
            >
              {events.map((ev) => (
                <option key={ev.id} value={ev.id}>
                  {ev.title}
                </option>
              ))}
            </select>
          )}
          <span
            className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
              wsState === "live"
                ? "bg-emerald-100 text-emerald-900"
                : "bg-amber-100 text-amber-900"
            }`}
          >
            {wsState === "live" ? "● Live" : wsState === "reconnecting" ? "⟳ Reconnecting…" : "○ Connecting…"}
          </span>
        </div>
      </div>

      {/* Legend — state is NEVER shown by colour alone */}
      <div className="flex flex-wrap gap-3 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-medium text-slate-800">
        <span className="flex items-center gap-1.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded border-2 border-slate-400 bg-white text-[10px]">
            ·
          </span>
          Free
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded border-2 border-blue-800 bg-blue-700 text-[10px] font-bold text-white">
            ✓
          </span>
          Selected
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded border-2 border-amber-700 bg-amber-100 text-[10px] font-bold text-amber-900">
            H
          </span>
          Held
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded border-2 border-slate-500 bg-slate-200 text-[10px] font-bold text-slate-700">
            ×
          </span>
          Sold
        </span>
      </div>

      {conflictMsg && (
        <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm font-medium text-amber-950">
          {conflictMsg}
        </div>
      )}

      {violations.length > 0 && (
        <div role="alert" className="rounded-xl border border-red-300 bg-red-50 p-3 text-sm text-red-950">
          <p className="font-semibold">Please adjust your selection:</p>
          <ul className="mt-1 list-disc pl-5">
            {violations.map((v, idx) => (
              <li key={idx}>
                <span className="font-semibold">{v.rule}:</span> {v.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="min-w-0 space-y-4 lg:col-span-2">
          <div className="rounded-lg bg-slate-900 py-2 text-center text-xs font-bold tracking-widest text-white">
            STAGE
          </div>

          {sections.map((sec) => {
            const rows = grouped.get(sec.name);
            if (!rows) return null;
            return (
              <section key={sec.name} className="min-w-0 rounded-xl border border-slate-200 bg-white p-3 sm:p-4">
                <div className="mb-3 flex items-center justify-between border-b border-slate-100 pb-2">
                  <h2 className="text-sm font-bold text-slate-900">{sec.name}</h2>
                  <span className="text-xs font-semibold text-slate-700">BDT {formatBdt(sec.price_poisha)}</span>
                </div>
                <div className="max-w-full space-y-2 overflow-x-auto pb-1">
                  {Array.from(rows.entries()).map(([rowName, rseats]) => (
                    <div key={rowName} className="flex items-center gap-1.5">
                      <span className="w-6 shrink-0 text-xs font-bold text-slate-700">{rowName}</span>
                      <div className="flex gap-1">
                        {rseats.map((seat) => {
                          const isSel = selected.includes(seat.label);
                          const disabled = seat.state !== "FREE";
                          const marker = isSel ? "✓" : seat.state === "HELD" ? "H" : seat.state === "SOLD" ? "×" : String(seat.number);
                          const cls = isSel
                            ? "border-blue-900 bg-blue-700 text-white"
                            : seat.state === "HELD"
                            ? "cursor-not-allowed border-amber-700 bg-amber-100 text-amber-900"
                            : seat.state === "SOLD"
                            ? "cursor-not-allowed border-slate-400 bg-slate-200 text-slate-700 line-through"
                            : "border-slate-300 bg-white text-slate-900 hover:border-blue-600 hover:bg-blue-50";
                          return (
                            <button
                              key={seat.id}
                              type="button"
                              disabled={disabled}
                              aria-pressed={isSel}
                              aria-label={`Seat ${seat.label}, ${seat.section}, BDT ${formatBdt(seat.price_poisha)}, ${isSel ? "Selected" : seat.state}`}
                              onClick={() => toggleSeat(seat)}
                              className={`flex h-8 w-8 shrink-0 items-center justify-center rounded border text-[11px] font-bold transition ${cls}`}
                            >
                              {marker}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            );
          })}
        </div>

        {/* Sticky Checkout Summary */}
        <aside className="rounded-xl border border-slate-200 bg-white p-4 lg:sticky lg:top-20 lg:self-start">
          <h2 className="text-base font-bold text-slate-900">Your Selection</h2>
          {selected.length === 0 ? (
            <p className="mt-2 text-sm text-slate-600">Select free seats on the map to see pricing and hold them.</p>
          ) : (
            <div className="mt-3 space-y-3">
              <div className="flex flex-wrap gap-1.5">
                {selected.map((lbl) => (
                  <button
                    key={lbl}
                    type="button"
                    onClick={() => setSelected((p) => p.filter((x) => x !== lbl))}
                    className="rounded-full bg-blue-100 px-2.5 py-1 text-xs font-semibold text-blue-900"
                  >
                    {lbl} ×
                  </button>
                ))}
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700">Coupon code</label>
                <input
                  type="text"
                  value={coupon}
                  onChange={(e) => setCoupon(e.target.value.toUpperCase())}
                  placeholder="STAGE15"
                  className="mt-1 w-full rounded border border-slate-300 px-3 py-1.5 text-sm uppercase"
                />
              </div>

              {preview && (
                <dl className="space-y-1 border-t border-slate-200 pt-3 text-xs">
                  <div className="flex justify-between">
                    <dt className="text-slate-600">Gross</dt>
                    <dd className="font-medium">BDT {formatBdt(preview.gross_poisha)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-600">Early bird</dt>
                    <dd className="font-medium text-emerald-800">- BDT {formatBdt(preview.early_bird_poisha)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-600">Discount {preview.discount_code ? `(${preview.discount_code})` : ""}</dt>
                    <dd className="font-medium text-emerald-800">- BDT {formatBdt(preview.discount_poisha)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-600">Service fee</dt>
                    <dd className="font-medium">BDT {formatBdt(preview.service_fee_poisha)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-600">VAT (5%)</dt>
                    <dd className="font-medium">BDT {formatBdt(preview.vat_poisha)}</dd>
                  </div>
                  <div className="flex justify-between border-t border-slate-200 pt-2 text-sm font-bold text-slate-900">
                    <dt>Payable</dt>
                    <dd>BDT {formatBdt(preview.payable_poisha)}</dd>
                  </div>
                </dl>
              )}

              <button
                type="button"
                disabled={holding}
                onClick={holdSelection}
                className="w-full rounded-lg bg-blue-700 py-2.5 text-sm font-bold text-white hover:bg-blue-800 disabled:opacity-60"
              >
                {holding ? "Holding seats…" : `Hold ${selected.length} seat(s) & Checkout`}
              </button>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
