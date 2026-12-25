# Decisions & Checkpoints (D1–D7, C1–C4)

---

## Checkpoints

### C1 — Locking Only Requested Seats in Row E
If request A holds `E-1, E-2` and request B holds `E-4, E-5` simultaneously while locking only their requested seat rows, neither transaction blocks the other. Both inspect the row before the other commits, both see `E-3` flanked by free seats, and both commit—leaving **`E-3` stranded as a lonely seat**.

**What we lock instead:** inside a single `transaction.atomic()` block, we lock **every seat in every row touched by the selection** using `SELECT ... FROM ticketing_seat WHERE venue_id = %s AND row IN (...) ORDER BY row, number FOR UPDATE`. Request B waits until request A commits, sees `E-1` and `E-2` occupied, and cleanly rejects `E-4, E-5` with `LONELY_SEAT`. Ordering by `(row, number)` also prevents deadlocks when seat lists arrive in opposite orders (`TC-07`).

### C2 — Why Floats Fail for Money & Hand Calculation for TC-11
Binary IEEE-754 floats cannot represent base-10 fractions like `0.1`, `0.025`, or `0.05` exactly (`0.1 + 0.2 == 0.30000000000000004`), so rounding errors accumulate across seats, discounts, fees, and VAT. We store and compute **all money as integer poisha** (`1 BDT = 100 poisha`) using exact half-up integer division `divmod(n, d)` with `r * 2 >= d`.

**TC-11 hand calculation** (`H-1, H-2, H-3, H-4`, SILVER = `1,275.00 BDT` = `127,500` poisha each, at `31 Dec 2026 23:59:59` Asia/Dhaka, coupon `STAGE15`):
1. Gross: `4 × 127,500 = 510,000` poisha (`5,100.00`).
2. Early bird (12%): per seat `127,500 × 1200 / 10000 = 15,300` (`153.00`); total `61,200` (`612.00`). Subtotal: `510,000 − 61,200 = 448,800` (`4,488.00`).
3. Coupon `STAGE15` requires subtotal `≥ 5,000.00`, so it is ineligible. Group P2 (8% for 4+ seats): `448,800 × 800 / 10000 = 35,904.00` → `35,904` (`359.04`).
4. After discount: `448,800 − 35,904 = 412,896` (`4,128.96`).
   - Service fee (2.5%): `412,896 × 250 / 10000 = 10,322.4` poisha → remainder `4000 < 5000` → **rounds down to `10,322` (`103.22`)**.
5. VAT (5% of `412,896 + 10,322 = 423,218`):
   - `423,218 × 500 / 10000 = 21,160.9` poisha → remainder `9000 ≥ 5000` → **rounds half-up to `21,161` (`211.61`)**.
6. Payable: `423,218 + 21,161 = 444,379` poisha → `÷ 100 = 4,443.79` → **rounds half-up to `4,444.00` BDT (`444,400` poisha)**.

### C3 — Server Commits Payment, Then Crashes Before Reply & Ticket Job
1. Because the `Payment`, `Booking.status = PAID`, `BookingSeat.state = SOLD`, and `WebhookEvent.processed = True` commit together inside one DB transaction, **the money and seats are safe and consistent**.
2. The payment gateway never gets a `2xx`, so it retries the webhook with the same `event_id` (and a fresh timestamp/signature).
3. On retry, our handler verifies the HMAC signature, logs the raw retry event to `WebhookEvent`, sees `Payment.gateway_event_id == event_id` already exists, and returns `200 OK` (`duplicate_event`) with zero double-charging.
4. For the missing ticket job, the `generate_tickets_for_booking` Celery task is idempotent (`get_or_create` on `OneToOneField(booking_seat)`), and a periodic sweep can re-enqueue any `PAID` booking where `tickets_generated_at IS NULL`.

### C4 — Why Page 5,000 Is Slow With an Index & Fix
With `OFFSET 100000 LIMIT 20`, PostgreSQL must still walk and discard 100,000 index entries and heap tuples before returning 20 rows, so latency grows linearly with page number. We use **keyset (cursor) pagination** on `(held_at, id)` backed by composite index `idx_booking_evt_held_id`: `WHERE (held_at, id) < (%s, %s) ORDER BY held_at DESC, id DESC LIMIT 20`. That seeks directly to the cursor in O(log N) regardless of depth.

---

## Decision Points

### D1 — Preventing Double Sales
We use a **mix**: deterministic row-level locking (`SELECT ... FOR UPDATE` ordered by `row, number`) **plus** PostgreSQL partial unique constraints (`uniq_sold_event_seat` where `state = 'SOLD'`, `uniq_held_event_seat` where `state = 'HELD'`). Row locks serialize the lonely-seat check and seat claims cleanly, while the partial unique constraints make a double sale mathematically impossible even if future code forgets a lock. I rejected relying on `SERIALIZABLE` isolation alone because it creates retry storms under 50-way contention (`TC-05`) and pushes retry complexity onto every caller.

### D2 — Last Two Side-by-Side Free Seats
Under the plain lonely-seat rule (`allow_d2_last_two=False`, the default), buying 1 of the last 2 adjacent free seats is blocked because it leaves 1 stranded seat. The hold engine accepts `allow_d2_last_two=True` as a strict opt-in exception that activates **only** when a row has exactly 2 free seats remaining and they are adjacent—so `TC-02` and `TC-03` always remain strictly enforced and passing. I kept the default strict to protect revenue and match the plain rule in `Q6`.

### D3 — Payment Succeeds 1 Minute After Hold Expired
- **Seats still free:** the transaction sees no conflicting `HELD`/`SOLD` row for another booking, atomically re-claims the seats as `SOLD`, marks the booking `PAID`, broadcasts `SEATS_SOLD`, and issues tickets.
- **Someone else holds or bought them:** the new owner keeps the seats (enforced by query check and partial unique constraint). The late payment is persisted with status `NEEDS_REFUND` and surfaced on the organizer anomalies view; the customer checkout page clearly tells them their payment was safely recorded and flagged for refund.

### D4 — Booking States & Transitions
States: `HELD`, `PAYMENT_FAILED`, `EXPIRED`, `CANCELLED`, `PAID`, `PARTIALLY_REFUNDED`, `REFUNDED`, `NEEDS_REFUND`, `AMOUNT_MISMATCH`.
Allowed transitions are declared explicitly in `Booking.ALLOWED_TRANSITIONS` (`models.py`), and every webhook/cancellation path runs inside `transaction.atomic()` with `select_for_update()` on the `Booking` row. Terminal states (`REFUNDED`, `CANCELLED`) have empty transition sets, and late `payment.failed` events can never downgrade a `PAID` booking (`TC-17`).

### D5 — Seat Map Design (Mobile-First)
On a 360px phone, horizontal row containers scroll smoothly within each section card while keeping the row label (`A`, `B`, `C`…) pinned on the left, the `STAGE` banner at top, and a clear legend showing both shape/symbol and colour (`·` Free, `✓` Selected, `H` Held, `×` Sold) for WCAG AA compliance and colour-blind accessibility. Every seat is a native `<button>` with `aria-pressed` and full `aria-label` (seat, section, price, state) for keyboard-only navigation. I dropped rendering the whole venue as a scaled-down SVG because buttons become too small to tap reliably on 360px screens.

- Desktop seat map: [docs/screenshots/seat-map-desktop.png](docs/screenshots/seat-map-desktop.png)
- Mobile (360px) seat map: [docs/screenshots/seat-map-mobile-360.png](docs/screenshots/seat-map-mobile-360.png)

### D6 — Detecting & Catching Up on 20 Missed WebSocket Messages
Every seat mutation increments `Event.version` inside the DB transaction and appends a row to `SeatEventLog(event, seq, payload)`. The browser tracks `lastSeqRef`. When a frame arrives with `seq > lastSeq + 1`, or immediately on WebSocket reconnect, the client sends `{"type": "sync", "last_seq": N}` and also refreshes the authoritative snapshot from `GET /events/:id/seats/` without reloading the page.

### D7 — 20,000 Concurrent Viewers Opening the Seat Map
**What breaks first:** repeated uncached `GET /events/:id/seats/` database queries and WebSocket connection fan-out inside a single Daphne process.
**Order of fixes (not built):**
1. Cache the serialized seat map snapshot in Redis for 250–500ms (or invalidate on seat-event publish) behind Nginx/CDN so 20k reads become RAM hits.
2. Horizontally scale ASGI WebSocket pods backed by Redis pub/sub (or offload broadcast fan-out to a dedicated gateway like Centrifugo/Ably).
3. Add a waiting-room / queue token gate before checkout so hold requests arrive at a controlled rate instead of spiking row locks.
4. Put PgBouncer in transaction-pooling mode in front of PostgreSQL and scale read replicas for organizer reports.
