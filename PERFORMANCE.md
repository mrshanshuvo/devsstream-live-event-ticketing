# PERFORMANCE.md — Part F Benchmarking (200,000 Paid Bookings)

## Benchmark Setup
Generate 200,000 paid bookings for a dedicated large test event via PostgreSQL `COPY`:
```bash
docker compose exec api python manage.py seed_big_data --count 200000
```

## Optimizations Implemented

1. **Composite covering indexes on `ticketing_booking`:**
   - `idx_booking_evt_st_held (event_id, status, held_at)` — powers the `revenue` report range scan without touching unrelated statuses or events.
   - `idx_booking_evt_held_id (event_id, held_at, id)` — powers **keyset (cursor) pagination** so deep pages (e.g. row 100,000) stay O(log N).
   - `idx_booking_evt_email (event_id, customer_email)` — supports prefix search (`istartswith`) cleanly.
2. **Composite indexes on `ticketing_bookingseat`:**
   - `idx_bseat_evt_sec_state (event_id, section_id, state)` — powers section occupancy and refund aggregation in a single pass.
3. **Denormalized `customer_email` on `Booking`:** eliminates joining `ticketing_user` across 200k rows.
4. **Zero N+1 queries (strictly constant query count for 10 or 100 rows — `TC-22`):**
   - `revenue`: **1 SQL query** using CTE + `generate_series` + `(held_at AT TIME ZONE 'Asia/Dhaka')::date`.
   - `occupancy`: **1 SQL query** with `COUNT(*) FILTER (WHERE state = 'SOLD')`.
   - `bookings`: **2 SQL queries** (1 keyset page query + 1 batched `booking_id__in=page_ids` query for seat labels).

## Measured Results (200,000 Paid Bookings, Docker PostgreSQL 16)

Seed command output:
```text
Generating 200,000 paid bookings for event id=2 via PostgreSQL COPY...
Inserted 200,000 bookings in 13.7s (event id=2).
```

### Live API Endpoint Latencies (`event_id = 2`, 200,000 rows)
| Endpoint | Status | Time |
| --- | --- | --- |
| `GET /reports/events/2/revenue/?from=2026-12-01&to=2027-01-15` (all 200k rows) | 200 | **109.9 ms** |
| `GET /reports/events/2/revenue/?from=2026-12-10&to=2026-12-16` (7-day window) | 200 | **95.6 ms** |
| `GET /reports/events/2/occupancy/` | 200 | **4.1 ms** |
| `GET /reports/events/2/bookings/?limit=25` (keyset page 1) | 200 | **5.6 ms** |
| `GET /reports/events/2/anomalies/` | 200 | **3.1 ms** |
| `GET /events/1/seats/` | 200 | **18.0 ms** |

### `EXPLAIN (ANALYZE, BUFFERS)` — Live PostgreSQL Output

#### 1. Revenue Report — Full 46-Day Window (200,000 / 200,006 rows)
- **Planning Time:** `1.985 ms`
- **Execution Time:** **`120.917 ms`** (well under the 300 ms budget)
- Because 99.997% of rows match the full-event filter, PostgreSQL's planner chooses a `Seq Scan` + `HashAggregate` (`shared hit=5737`, 1 batch, 1,561 kB memory) rather than an index scan.

#### 2. Revenue Report — Narrow 7-Day Window (46,523 rows)
- **Planning Time:** `2.990 ms`
- **Execution Time:** **`39.377 ms`**
- Uses **`Bitmap Index Scan on idx_booking_evt_st_held`** (`shared hit=241` on index, `1571` total) + `GroupAggregate`.

#### 3. Keyset Pagination (`ORDER BY held_at DESC, id DESC LIMIT 25`)
- **Planning Time:** `0.304 ms`
- **Execution Time:** **`0.087 ms`**
- Uses **`Index Scan Backward using idx_booking_evt_held_id`** (`shared hit=7`).

### Why It Improves
- **Before optimization** (naive `WHERE created_at::date = '...'` with Python loop over rows):
  - Full sequential scan because wrapping the column in `::date` prevents index usage.
  - `O(N)` additional ORM queries for `booking.user.email` and `booking.seats.all()`.
- **After optimization** (range predicate on raw `held_at` + `idx_booking_evt_st_held` + SQL `GROUP BY` + `generate_series`):
  - Single Index / Bitmap Index Scan over selective event/status/date windows (`39.377 ms` for 46,523 rows), and `120.917 ms` even across all 200,000 rows.
  - Constant **1 query** for revenue, **1 query** for occupancy, **2 queries** for paginated bookings.
  - Keyset pagination replaces `OFFSET 100000` with `(held_at, id) < (cursor_held_at, cursor_id)` (`0.087 ms`).
