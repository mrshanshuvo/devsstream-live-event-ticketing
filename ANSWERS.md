# ANSWERS.md (Q1–Q7)

Generated directly by running:

```bash
python backend/compute_answers.py
```

All currency uses integer poisha (`1 BDT = 100 poisha`). All business days use `Asia/Dhaka` (`UTC+06:00`).

---

## Q1 — Payable of Each Appendix B Booking & Total

| Booking | Time (UTC) | Seats | Coupon | Gross | Early Bird | Subtotal | Discount | Fee | VAT | **Payable (BDT)** |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **B1** | `2026-12-30T17:45:00Z` | `A-1, A-2` | — | 7,000.00 | 0.00 | 7,000.00 | 0.00 | 150.00 | 357.50 | **7,508.00** |
| **B2** | `2026-12-30T18:15:00Z` | `C-1..C-4` | `STAGE15` | 9,000.00 | 1,080.00 | 7,920.00 | 633.60 (`P2_GROUP`) | 150.00 | 371.82 | **7,808.00** |
| **B3** | `2026-12-31T17:59:59Z` | `G-1..G-3` | `STAGE15` | 3,825.00 | 459.00 | 3,366.00 | 0.00 | 84.15 | 172.51 | **3,623.00** |
| **B4** | `2026-12-31T18:00:00Z` | `G-4..G-6` | `STAGE15` | 3,825.00 | 0.00 | 3,825.00 | 0.00 | 95.63 | 196.03 | **4,117.00** |
| **B5** | `2027-01-09T18:00:00Z` | `D-5, D-6, D-7, H-8` | `STAGE15` | 8,025.00 | 0.00 | 8,025.00 | 642.00 (`P2_GROUP`) | 150.00 | 376.65 | **7,910.00** |
| **B6** | `2027-01-10T06:30:00Z` | `A-3..A-8` | — | 21,000.00 | 0.00 | 21,000.00 | 1,680.00 (`P2_GROUP`) | 150.00 | 973.50 | **20,444.00** |
| **TOTAL** | | | | | | | | | | **51,410.00** |

---

## Q2 — Revenue per Business Day (`Asia/Dhaka`)

| Business Day (`Asia/Dhaka`) | Bookings | Revenue (BDT) |
|---|---|---:|
| `2026-12-30` | B1 | **7,508.00** |
| `2026-12-31` | B2, B3 | **11,431.00** |
| `2027-01-01` | B4 | **4,117.00** |
| `2027-01-10` | B5, B6 | **28,354.00** |

**Bookings that land on the wrong day if grouped by UTC date:**
- **B2**: UTC `2026-12-30` vs. Asia/Dhaka **`2026-12-31`** (`00:15` BD)
- **B4**: UTC `2026-12-31` vs. Asia/Dhaka **`2027-01-01`** (`00:00` BD)
- **B5**: UTC `2027-01-09` vs. Asia/Dhaka **`2027-01-10`** (`00:00` BD)

---

## Q3 — Step-by-Step Working for B5

`B5` = `D-5, D-6, D-7` (GOLD, `2,250.00` each) + `H-8` (SILVER, `1,275.00`) at `2027-01-09T18:00:00Z` = **`2027-01-10 00:00:00` Asia/Dhaka**, coupon `STAGE15`.

1. **Gross:** `3 × 225,000 + 127,500 = 802,500` poisha (**`8,025.00`**)
2. **Early bird (P1):** `0` — expired at `2027-01-01 00:00:00` Asia/Dhaka.
   - **Subtotal:** `802,500` (**`8,025.00`**)
3. **Booking discount:**
   - **Why B5 does NOT get `STAGE15`:** the coupon is valid only *"if `at` is **before** 10 January 2027, 00:00 (Asia/Dhaka)"*. `2027-01-09T18:00:00Z` is **exact midnight `2027-01-10 00:00:00` Asia/Dhaka**, so it is **not strictly before** the cutoff.
   - **P2 Group (4 seats, 8%):** `802,500 × 800 / 10000 = 64,200` (**`642.00`**) exact.
   - Base after discount: `802,500 − 64,200 = 738,300` (**`7,383.00`**).
4. **Service fee (2.5%):** `738,300 × 250 / 10000 = 18,457.5` poisha → clamped to max **`15,000` (`150.00`)**.
5. **VAT (5%):** `(738,300 + 15,000) × 500 / 10000 = 753,300 × 500 / 10000 = 37,665` (**`376.65`**) exact.
6. **Payable:** `753,300 + 37,665 = 790,965` poisha = `7,909.65` → rounds half-up to **`7,910.00` BDT (`791,000` poisha)**.

---

## Q4 — B2 Cancels `C-3` and `C-4` at `2027-01-12T13:00:01Z`

- Event starts `2027-01-15T13:00:00Z` (`2027-01-15 19:00:00` Asia/Dhaka).
- Time remaining: **`71h 59m 59s`** (1 second **less** than 72 hours) → **`50% (>=24h)` tier** applies.
- Net price per seat in B2 (`C-1..C-4`): `7,286.40 / 4 = 1,821.60` (`182,160` poisha) each.
- Refund per seat: `182,160 × 50% = 91,080` (`910.80`).
- **Total refunded for `C-3` + `C-4`: `BDT 1,821.60`** (service fee and VAT are not refunded).

---

## Q5 — Section Occupancy After Q4

| Section | Seats Sold | Capacity | **Occupancy** |
|---|---:|---:|---:|
| **VIP** | 8 (`A-1..A-8`) | 20 | **40.00%** |
| **GOLD** | 5 (`C-1, C-2, D-5, D-6, D-7`) | 48 | **10.42%** |
| **SILVER** | 7 (`G-1..G-6, H-8`) | 90 | **7.78%** |

---

## Q6 — Fewest Single Seats Sold in Empty Row C (12 Seats) Before Blocked

**Answer: 4 seats.**

One valid arrangement (where `X` = sold, `.` = free):
```text
Seat:   1  2  3  4  5  6  7  8  9 10 11 12
State:  .  .  X  .  .  X  .  .  X  .  .  X
```
Wait — check seat 12: seat 11 is free and would not be lonely. Every remaining free pair must be of size **2** (`..`):
```text
Seat:   1  2  3  4  5  6  7  8  9 10 11 12
State:  .  .  X  .  .  X  .  .  X  .  .  .
```
With **`X = {3, 6, 9}`**, you still have `11` open (taking `11` leaves `10` lonely, taking `12` leaves `10,11` ok). In fact, taking **`{3, 6, 9, 12}`** blocks **every** remaining free seat:
- Free pairs are `(1,2)`, `(4,5)`, `(7,8)`, `(10,11)`.
- Buying any single seat inside a pair of 2 immediately leaves the other seat isolated against a sold seat or a wall!
- **Why fewer than 4 is impossible:** every sold seat can sit between at most 2 free blocks, and each block can be blocked from single-seat booking only when its length is **≤ 2** (a block of length 3 like `. . .` allows buying the middle seat or an edge depending on neighbors; specifically, picking the middle seat leaves two lonely seats—wait, picking an edge leaves 2, which IS allowed!). Formally, partitioning 12 seats into `k` sold seats + `(k+1)` gaps of size `≤ 2` requires `12 − k ≤ 2(k+1)` → `10 ≤ 3k` → `k ≥ 4` (ceiling of `10/3`). Therefore **4** is the exact mathematical minimum.

---

## Q7 — Appendix C Second Example HMAC-SHA256 Signature

For secret `whsec_fullstack_test`, timestamp `1798700300`, and exact body:
```json
{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}
```
Computed by `backend/compute_answers.py`:
```text
122db64ebf4ce33508c07469890222bfa31bc97269f8592d17cc77e9f5589b88
```
