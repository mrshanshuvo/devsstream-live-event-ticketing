# Live Event Ticketing Platform

Full-stack ticketing platform built with **Django 5.1 + DRF + PostgreSQL 16 + Redis 7 + Celery + Django Channels (WebSockets)** and **Next.js 15 (App Router) + TypeScript (strict) + Tailwind CSS**.

- **Ownership:** Independent technical assessment project by [Shahid Hasan Shovu](https://github.com/mrshanshuvo).
- **CI:** GitHub Actions (`.github/workflows/ci.yml`) runs `compute_answers.py`, `pytest ticketing/tests/` against PostgreSQL 16 & Redis 7 services, plus Next.js `typecheck` and production `build`.

## Quick Start (`docker compose up`)

```bash
cp .env.example .env   # optional; sensible local dev defaults exist in docker-compose.yml
docker compose up --build
```

Services started automatically (with migrations + Appendix A venue + Appendix B bookings seeded):
- **Web (Next.js):** http://localhost:3000
- **API & WebSockets (Daphne):** http://localhost:8000 (`ws://localhost:8000/ws/events/1/seats/`)
- **PostgreSQL 16:** `localhost:5433`
- **Redis 7:** `localhost:6380`
- **Celery Worker + Beat:** idempotent ticket generation & periodic hold expiry broadcast

### Seeded Accounts
- **Customer:** `customer@example.com` / `CustomerPass123!`
- **Organizer:** `organizer@example.com` / `OrganizerPass123!`

*(Override via `SEED_CUSTOMER_*` / `SEED_ORGANIZER_*` in `.env`.)*

## Architecture

```text
Browser (Next.js, TypeScript strict, 360px mobile + keyboard + WCAG AA)
   ├── HTTP REST (JWT Bearer) ──► Daphne ASGI (Django + DRF)
   └── WebSocket (seq catch-up) ─► Django Channels ──► Redis Channel Layer
                                         │
                                         ├── PostgreSQL 16 (row locks + partial unique constraints)
                                         └── Celery Worker + Beat (tickets + expired hold sweep)
```

## Key Database Constraints & Indexes
- `BookingSeat.uniq_sold_event_seat`: partial unique index on `(event, seat) WHERE state = 'SOLD'` (double sale impossible).
- `BookingSeat.uniq_held_event_seat`: partial unique index on `(event, seat) WHERE state = 'HELD'`.
- `Booking.uniq_booking_user_event_idem`: partial unique index on `(user, event, idempotency_key) WHERE idempotency_key IS NOT NULL`.
- `idx_booking_evt_st_held`, `idx_booking_evt_held_id`, `idx_booking_evt_email`, `idx_bseat_evt_sec_state`, `idx_seatlog_evt_seq`.
- `WebhookEvent`: append-only table; nothing is deleted.

## Auth Choice (Part E)
We use **JWT (`djangorestframework-simplejwt`)** stored in browser `localStorage` for this single-page assessment demo because the API and Next.js frontend run on separate origins (`:8000` / `:3000`) and WebSocket auth accepts the same short-lived token cleanly. In a production deployment, refresh tokens should move to `HttpOnly; Secure; SameSite=Lax` cookies.

## Tests

```bash
# Pure pricing & Appendix B/C verification (works without Docker)
python backend/compute_answers.py

# Full automated suite against real PostgreSQL (inside Docker)
docker compose exec api pytest ticketing/tests/

# TypeScript strict check
cd web && npm run typecheck
```

## Deliverables
- [DECISIONS.md](DECISIONS.md) — `D1–D7` and `C1–C4` (with desktop & 360px mobile screenshots linked in `D5`)
- [ANSWERS.md](ANSWERS.md) — `Q1–Q7` generated directly by `backend/compute_answers.py`
- [PERFORMANCE.md](PERFORMANCE.md) — Part F index strategy & measured `EXPLAIN (ANALYZE, BUFFERS)` results on 200,000 bookings (all endpoints `< 300 ms`: revenue full 46d `109.9 ms`, 7d `95.6 ms`, occupancy `4.1 ms`, keyset bookings `5.6 ms`, anomalies `3.1 ms`)
- [REVIEW.md](REVIEW.md) — Part G code review of Appendix D (12 real issues, ranked most serious first)
- Screenshots: [seat-map-desktop.png](docs/screenshots/seat-map-desktop.png) · [seat-map-mobile-360.png](docs/screenshots/seat-map-mobile-360.png)

## What Is Unfinished / Known Limits
- Live demo hosting and waiting-list notifications are intentionally deferred so all core Parts A–G remain compact, verified, and self-contained.
- Live WebSocket reconnect & multi-browser timing was verified in code and automated tests; manual 2-browser recording is optional.

## Actual Hours Spent
- Initial scaffold, core engines (A–C, E–F), Next.js UI (D), docs (`DECISIONS`, `ANSWERS`, `PERFORMANCE`, `REVIEW`, `README`), test suite, live Docker verification, 200k-row benchmarking, screenshot capture, and clean-startup audit: ~1 focused session.
