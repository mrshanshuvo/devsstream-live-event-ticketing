# REVIEW.md — Part G Code Review of Appendix D

Ranked **most serious first** (12 real defects — zero style nitpicks).

---

### 1. SQL Injection in `sales_report` (Critical — Security)
- **Line:** `cur.execute(f"SELECT id FROM booking WHERE event_id = {event_id} AND created_at::date = '{day}'")`
- **What goes wrong:** `day` is interpolated directly from `request.GET["date"]`. Passing `2026-12-30' OR 1=1 --` dumps every booking from every event in the database, or permits destructive stacked queries on permissive drivers.
- **Fix:** Always use parameterized queries: `cur.execute("SELECT id FROM booking WHERE event_id = %s AND (held_at AT TIME ZONE 'Asia/Dhaka')::date = %s", [event_id, day])`.

### 2. Missing Auth & IDOR on `create_hold` (Critical — Security)
- **Line:** `user = User.objects.get(id=request.data["user_id"])`
- **What goes wrong:** Any unauthenticated caller can pass someone else's `user_id` and create holds or exhaust rate limits on their account.
- **Fix:** Require authentication (`IsAuthenticated`) and always read `user = request.user` from the server session/JWT.

### 3. Double-Sale Race Condition in `create_hold` (Critical — Concurrency)
- **Line:** `if Hold.objects.filter(seat=seat, expires_at__gt=datetime.now()).exists(): ... Hold.objects.create(...)`
- **What goes wrong:** Classic TOCTOU check-then-insert with no transaction and no lock. Two parallel requests for `C-1` both see `exists() == False` and both insert holds/sell the same seat.
- **Fix:** Wrap in `transaction.atomic()`, lock every seat in the touched row(s) with `select_for_update().order_by("row", "number")`, and add PostgreSQL partial unique constraints on `(event_id, seat_id)` for `HELD` and `SOLD`.

### 4. Non-Atomic Partial Holds & Missing `Idempotency-Key` (High — Correctness)
- **Line:** `for seat in seats: ... Hold.objects.create(...)`
- **What goes wrong:** If seat 1 is free and seat 2 is taken, seat 1 stays held even though the endpoint returned `{"error": "Seat taken"}` (with HTTP 200!). A double click or network retry also fails or duplicates holds.
- **Fix:** Validate all seats and rules inside one atomic transaction (all or nothing), return HTTP `409` listing all taken seats, and support `Idempotency-Key` with a unique DB constraint.

### 5. Payment Webhook Verifies Re-Serialized JSON & Non-Constant-Time Compare (Critical — Security)
- **Line:** `expected = hmac.new(SECRET, json.dumps(body).encode(), hashlib.sha256).hexdigest()` / `if expected == request.headers["X-Signature"]:`
- **What goes wrong:** `json.dumps(body)` changes whitespace/key ordering, so valid signatures fail and attackers can manipulate formatting; `==` leaks timing information; and there is no `X-Timestamp` check against replay attacks.
- **Fix:** Compute HMAC over `f"{timestamp}.".encode() + request.body` (raw bytes), reject timestamps older/newer than 5 minutes, and compare with `hmac.compare_digest()`.

### 6. Unbounded Webhook Replay & Out-of-Order Downgrade (High — Correctness)
- **Line:** `booking.status = "PAID" if body["type"] == "payment.succeeded" else "FAILED"`
- **What goes wrong:** If `payment.failed` arrives *after* `payment.succeeded` (TC-17), a paid booking is overwritten to `FAILED`. Duplicate `payment.succeeded` events also call `send_ticket_email` multiple times and never store raw webhook events.
- **Fix:** Persist every webhook event append-only (`WebhookEvent`), deduplicate by unique `gateway_event_id`, enforce allowed state transitions under `select_for_update()`, and never downgrade `PAID` on a late failure.

### 7. Missing Webhook Amount Verification & Late-Payment Handling (High — Correctness)
- **Line:** `booking = Booking.objects.get(payment_ref=body["payment_ref"])` → unconditionally sets `PAID`
- **What goes wrong:** A webhook reporting `1 BDT` confirms a `7,220 BDT` booking. A webhook arriving after hold expiry silently steals seats bought by another customer.
- **Fix:** Verify `amount == booking.payable_poisha // 100` (otherwise mark `AMOUNT_MISMATCH`), and if seats are taken after expiry mark the late payment `NEEDS_REFUND` without disturbing the new owner.

### 8. Sending Email / Side Effects Synchronously Inside Webhook (High — Reliability)
- **Line:** `send_ticket_email(booking)`
- **What goes wrong:** Slow SMTP timeouts block the webhook response, causing the gateway to retry repeatedly. If email fails after `booking.save()`, tickets/receipts may fail or duplicate on retry.
- **Fix:** Commit DB changes first, return `200 OK` fast, and enqueue an **idempotent** background job (Celery) that creates tickets once (`get_or_create` on `booking_seat`).

### 9. Broadcasting WebSocket Events Before Transaction Commit (Medium — Concurrency)
- **Line:** `broadcast_seat(event_id, seat.id, "HELD")` inside the loop
- **What goes wrong:** If a later seat fails or the transaction rolls back, all open browsers falsely display the earlier seat as `HELD` until refresh.
- **Fix:** Publish WebSocket updates **only after** `transaction.atomic()` commits successfully.

### 10. Floating-Point Money & Wrong Tax/Discount Formula (High — Correctness)
- **Line:** `total = sum(float(s.section.price) for s in seats); round(total * 1.05, 2)`
- **What goes wrong:** Uses `float` (rounding drift) and ignores early bird, group/coupon discounts, service fee clamp, and whole-BDT rounding.
- **Fix:** Perform all calculations in exact integer poisha using a pure `price_booking()` function with half-up integer division.

### 11. Naive `datetime.now()` & Wrong UTC Date Grouping (Medium — Correctness)
- **Line:** `datetime.now()` and `created_at::date = '{day}'`
- **What goes wrong:** Naive local time causes timezone bugs; grouping by UTC date shifts Dhaka bookings between `00:00` and `05:59` BD time onto the previous day (e.g., B2, B4, B5 in Q2).
- **Fix:** Use one injectable UTC server clock (`clock.now()`) and convert with `AT TIME ZONE 'Asia/Dhaka'` when grouping business days.

### 12. Severe N+1 Queries in `sales_report` (Medium — Performance)
- **Line:** `for booking in Booking.objects.filter(id__in=ids): booking.user.email; booking.seats.all()`
- **What goes wrong:** For 1,000 bookings, this executes `1 + 1 + 1,000 + 1,000 = 2,002` SQL queries and times out on 200,000 rows. Also lacks authorization check for organizer ownership.
- **Fix:** Require `IsOrganizer` + event ownership, denormalize `customer_email` onto `Booking`, fetch seats with one batched `booking_id__in=ids` query, and use keyset pagination on `(held_at, id)`.
