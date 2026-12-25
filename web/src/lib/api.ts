export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const WS_URL = process.env.NEXT_PUBLIC_WS_URL ?? "ws://localhost:8000";

export type UserInfo = {
  id: number;
  email: string;
  role: "customer" | "organizer";
};

export type SeatItem = {
  id: number;
  label: string;
  row: string;
  number: number;
  section: string;
  price_poisha: number;
  state: "FREE" | "HELD" | "SOLD";
  mine: boolean;
  expires_at: string | null;
};

export type SectionInfo = {
  name: string;
  price_poisha: number;
  sort_order: number;
};

export type EventSummary = {
  id: number;
  title: string;
  venue: string;
  city?: string;
  starts_at: string;
  max_seats_per_booking: number;
  hold_duration_seconds: number;
  version: number;
};

export type PriceBreakdown = {
  gross_poisha: number;
  early_bird_poisha: number;
  subtotal_poisha: number;
  discount_code: string;
  discount_poisha: number;
  service_fee_poisha: number;
  vat_poisha: number;
  payable_poisha: number;
};

export type BookingSeatDetail = {
  label: string;
  row: string;
  number: number;
  section: string;
  state: string;
  unit_gross_poisha: number;
  early_bird_poisha: number;
  net_price_poisha: number;
  refund_poisha: number;
};

export type TicketItem = {
  id: string;
  code: string;
  seat_label: string;
  issued_at: string;
};

export type BookingDetail = {
  id: string;
  event_id: number;
  event_title: string;
  event_starts_at: string;
  customer_email: string;
  status: string;
  payment_ref: string;
  coupon_code: string;
  discount_code: string;
  gross_poisha: number;
  early_bird_poisha: number;
  subtotal_poisha: number;
  discount_poisha: number;
  service_fee_poisha: number;
  vat_poisha: number;
  payable_poisha: number;
  refunded_poisha: number;
  held_at: string;
  expires_at: string;
  paid_at: string | null;
  server_time: string;
  seats: BookingSeatDetail[];
  tickets: TicketItem[];
};

export function formatBdt(poisha: number): string {
  return (poisha / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("ticketing_access_token");
}

export function getStoredUser(): UserInfo | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem("ticketing_user");
  if (!raw) return null;
  try {
    return JSON.parse(raw) as UserInfo;
  } catch {
    return null;
  }
}

export function saveAuth(token: string, user: UserInfo): void {
  window.localStorage.setItem("ticketing_access_token", token);
  window.localStorage.setItem("ticketing_user", JSON.stringify(user));
}

export function clearAuth(): void {
  window.localStorage.removeItem("ticketing_access_token");
  window.localStorage.removeItem("ticketing_user");
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<{ ok: boolean; status: number; data: T }> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const res = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
  const data = (await res.json().catch(() => ({}))) as T;
  return { ok: res.ok, status: res.status, data };
}
