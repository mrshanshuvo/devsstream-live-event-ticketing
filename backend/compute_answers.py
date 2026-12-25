"""Run our pricing & HMAC code to verify TC-08..TC-13 and print exact ANSWERS.md Q1-Q7."""
import hashlib
import hmac
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, r"d:\Workspace\Personal Projects\mrshanshuvo-repos\devsstream-ticketing\backend")
from ticketing.clock import to_dhaka
from ticketing.pricing import PromotionInput, SeatInput, format_bdt, price_booking, refund_for_seat

PROMOS = [
    PromotionInput(
        "P1_EARLY_BIRD", "EARLY_BIRD", 1200,
        applies_to_sections=("GOLD", "SILVER"),
        valid_until=datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc),  # 2027-01-01 00:00 Asia/Dhaka
    ),
    PromotionInput("P2_GROUP", "GROUP", 800, min_seats=4),
    PromotionInput(
        "STAGE15", "COUPON", 1500,
        cap_poisha=60000,
        min_subtotal_poisha=500000,
        valid_until=datetime(2027, 1, 9, 18, 0, 0, tzinfo=timezone.utc),  # 2027-01-10 00:00 Asia/Dhaka
    ),
]

EVENT_START = datetime(2027, 1, 15, 13, 0, 0, tzinfo=timezone.utc)  # 2027-01-15 19:00 Asia/Dhaka

def s(label: str) -> SeatInput:
    row, num = label.split("-")
    if row in ("A", "B"):
        sec, price = "VIP", 350000
    elif row in ("C", "D", "E", "F"):
        sec, price = "GOLD", 225000
    else:
        sec, price = "SILVER", 127500
    return SeatInput(label, row, int(num), sec, price)

# ---- Section 9 assertions ----
X = [s("C-1"), s("C-2"), s("G-1"), s("G-2"), s("G-3")]
Y = [s(f"A-{i}") for i in range(1, 7)]
Z = [s(f"H-{i}") for i in range(1, 5)]

r8 = price_booking(X, PROMOS, "STAGE15", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc))
assert (r8.early_bird_poisha, r8.subtotal_poisha, r8.discount_poisha, r8.service_fee_poisha, r8.vat_poisha, r8.payable_poisha) == (99900, 732600, 60000, 15000, 34380, 722000)

r9 = price_booking(X, PROMOS, "STAGE15", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc))
assert (r9.early_bird_poisha, r9.subtotal_poisha, r9.discount_poisha, r9.service_fee_poisha, r9.vat_poisha, r9.payable_poisha) == (0, 832500, 66600, 15000, 39045, 819900)

r10 = price_booking(Y, PROMOS, "STAGE15", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc))
assert (r10.discount_poisha, r10.vat_poisha, r10.payable_poisha) == (168000, 97350, 2044400)

r11 = price_booking(Z, PROMOS, "STAGE15", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc))
assert (r11.subtotal_poisha, r11.discount_poisha, r11.service_fee_poisha, r11.vat_poisha, r11.payable_poisha) == (448800, 35904, 10322, 21161, 444400)

assert [x.net_price_poisha for x in r8.seats] == [181783, 181784, 103011, 103011, 103011]

ref1 = refund_for_seat(181783, EVENT_START, datetime(2027, 1, 12, 13, 0, 0, tzinfo=timezone.utc))[0] + refund_for_seat(103011, EVENT_START, datetime(2027, 1, 12, 13, 0, 0, tzinfo=timezone.utc))[0]
ref2 = refund_for_seat(181783, EVENT_START, datetime(2027, 1, 12, 13, 0, 1, tzinfo=timezone.utc))[0] + refund_for_seat(103011, EVENT_START, datetime(2027, 1, 12, 13, 0, 1, tzinfo=timezone.utc))[0]
assert (ref1, ref2) == (256315, 142398)
print("TC-08..TC-13: ALL EXACT MATCH!")

# ---- Appendix B bookings (Q1-Q5) ----
bookings = [
    ("B1", datetime(2026, 12, 30, 17, 45, 0, tzinfo=timezone.utc), ["A-1", "A-2"], None),
    ("B2", datetime(2026, 12, 30, 18, 15, 0, tzinfo=timezone.utc), ["C-1", "C-2", "C-3", "C-4"], "STAGE15"),
    ("B3", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc), ["G-1", "G-2", "G-3"], "STAGE15"),
    ("B4", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc), ["G-4", "G-5", "G-6"], "STAGE15"),
    ("B5", datetime(2027, 1, 9, 18, 0, 0, tzinfo=timezone.utc), ["D-5", "D-6", "D-7", "H-8"], "STAGE15"),
    ("B6", datetime(2027, 1, 10, 6, 30, 0, tzinfo=timezone.utc), [f"A-{i}" for i in range(3, 9)], None),
]

print("\n=== Q1: Payable per booking & total ===")
results = {}
total_payable = 0
rev_dhaka = defaultdict(int)
wrong_utc = []
for bid, at, labels, coupon in bookings:
    res = price_booking([s(l) for l in labels], PROMOS, coupon, at)
    results[bid] = (res, at)
    total_payable += res.payable_poisha
    dh = to_dhaka(at).date().isoformat()
    ut = at.date().isoformat()
    rev_dhaka[dh] += res.payable_poisha
    if dh != ut:
        wrong_utc.append((bid, ut, dh))
    print(f"  {bid}: gross={format_bdt(res.gross_poisha)} eb={format_bdt(res.early_bird_poisha)} sub={format_bdt(res.subtotal_poisha)} disc={res.discount_code or '-'}({format_bdt(res.discount_poisha)}) fee={format_bdt(res.service_fee_poisha)} vat={format_bdt(res.vat_poisha)} payable={format_bdt(res.payable_poisha)}")
print(f"  TOTAL PAYABLE = BDT {format_bdt(total_payable)}")

print("\n=== Q2: Revenue per Asia/Dhaka business day ===")
for day in sorted(rev_dhaka):
    print(f"  {day}: BDT {format_bdt(rev_dhaka[day])}")
print("  Wrong day under UTC:", wrong_utc)

print("\n=== Q3: B5 step-by-step ===")
b5 = results["B5"][0]
print(f"  Gross={format_bdt(b5.gross_poisha)}, EB={format_bdt(b5.early_bird_poisha)}, Subtotal={format_bdt(b5.subtotal_poisha)}, Discount={b5.discount_code} {format_bdt(b5.discount_poisha)}, Fee={format_bdt(b5.service_fee_poisha)}, VAT={format_bdt(b5.vat_poisha)}, Payable={format_bdt(b5.payable_poisha)}")

print("\n=== Q4: B2 cancels C-3 and C-4 at 2027-01-12T13:00:01Z ===")
b2 = results["B2"][0]
cancel_at = datetime(2027, 1, 12, 13, 0, 1, tzinfo=timezone.utc)
tot_ref = 0
for sb in b2.seats:
    print(f"  Seat {sb.label}: net={format_bdt(sb.net_price_poisha)}")
    if sb.label in ("C-3", "C-4"):
        rp, tier = refund_for_seat(sb.net_price_poisha, EVENT_START, cancel_at)
        tot_ref += rp
        print(f"    -> Cancel {sb.label}: refund={format_bdt(rp)} ({tier})")
print(f"  TOTAL B2 REFUND = BDT {format_bdt(tot_ref)}")

print("\n=== Q5: Occupancy per section after Q4 ===")
sold_counts = {"VIP": 0, "GOLD": 0, "SILVER": 0}
capacities = {"VIP": 20, "GOLD": 48, "SILVER": 90}
for bid, _, labels, _ in bookings:
    for l in labels:
        if bid == "B2" and l in ("C-3", "C-4"):
            continue
        sold_counts[s(l).section] += 1
for sec in ("VIP", "GOLD", "SILVER"):
    pct = sold_counts[sec] * 100.0 / capacities[sec]
    print(f"  {sec}: {sold_counts[sec]}/{capacities[sec]} = {pct:.2f}%")

print("\n=== Q7: Appendix C HMAC signatures ===")
body1 = b'{"event_id":"evt_1001","type":"payment.succeeded","payment_ref":"PAY-1001","amount":7220}'
sig1 = hmac.new(b"whsec_fullstack_test", b"1798700000." + body1, hashlib.sha256).hexdigest()
assert sig1 == "80b3d49b457bfe360e0575fcdb493bc3e406db312494266eddb9018c71d6d7d4"
print("  Example 1 verified OK:", sig1)
body2 = b'{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}'
sig2 = hmac.new(b"whsec_fullstack_test", b"1798700300." + body2, hashlib.sha256).hexdigest()
print("  Q7 Example 2 signature:", sig2)
