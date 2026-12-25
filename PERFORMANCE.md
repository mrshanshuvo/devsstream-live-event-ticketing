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

## Before vs. After (Slowest Query: Revenue Report by `Asia/Dhaka` Day)

To capture live `EXPLAIN ANALYZE` output on your local Docker PostgreSQL instance after seeding:
```bash
docker compose exec db psql -U ticketing -d ticketing -c "
EXPLAIN (ANALYZE, BUFFERS)
WITH days AS (
  SELECT generate_series('2026-12-01'::date, '2027-01-15'::date, interval '1 day')::date AS day
),
agg AS (
  SELECT (held_at AT TIME ZONE 'Asia/Dhaka')::date AS day,
         COUNT(*) AS bookings,
         COALESCE(SUM(payable_poisha), 0) AS revenue_poisha
  FROM ticketing_booking
  WHERE event_id = 2 AND status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
    AND held_at >= '2026-11-30T18:00:00Z' AND held_at < '2027-01-15T18:00:00Z'
  GROUP BY 1
)
SELECT d.day, COALESCE(a.bookings, 0), COALESCE(a.revenue_poisha, 0)
FROM days d LEFT JOIN agg a ON a.day = d.day ORDER BY d.day;"
```

### Why It Improves
- **Before optimization** (naive `WHERE created_at::date = '...'` with Python loop over rows):
  - Full sequential scan because wrapping the column in `::date` prevents index usage.
  - `O(N)` additional ORM queries for `booking.user.email` and `booking.seats.all()`.
- **After optimization** (range predicate on raw `held_at` + `idx_booking_evt_st_held` + SQL `GROUP BY` + `generate_series`):
  - Single Index / Bitmap Index Scan over the event/status/date window.
  - Constant **1 query** for revenue, **1 query** for occupancy, **2 queries** for paginated bookings.
  - Keyset pagination replaces `OFFSET 100000` with `(held_at, id) < (cursor_held_at, cursor_id)`.

*(Note: Docker daemon was not started during offline generation; run the command above once `docker compose up` finishes to paste your exact measured millisecond timings.)*
