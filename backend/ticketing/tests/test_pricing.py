import sys
from pathlib import Path
from datetime import datetime, timezone

import pytest

from ticketing.pricing import PromotionInput, SeatInput, price_booking, refund_for_seat

PROMOS = [
    PromotionInput("P1_EARLY_BIRD", "EARLY_BIRD", 1200, applies_to_sections=("GOLD", "SILVER"), valid_until=datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc)),
    PromotionInput("P2_GROUP", "GROUP", 800, min_seats=4),
    PromotionInput("STAGE15", "COUPON", 1500, cap_poisha=60000, min_subtotal_poisha=500000, valid_until=datetime(2027, 1, 9, 18, 0, 0, tzinfo=timezone.utc)),
]
EVENT_START = datetime(2027, 1, 15, 13, 0, 0, tzinfo=timezone.utc)


def s(label: str) -> SeatInput:
    row, num = label.split("-")
    if row in ("A", "B"):
        sec, price = "VIP", 350000
    elif row in ("C", "D", "E", "F"):
        sec, price = "GOLD", 225000
    else:
        sec, price = "SILVER", 127500
    return SeatInput(label, row, int(num), sec, price)


X = [s("C-1"), s("C-2"), s("G-1"), s("G-2"), s("G-3")]
Y = [s(f"A-{i}") for i in range(1, 7)]
Z = [s(f"H-{i}") for i in range(1, 5)]


def test_tc08_x_before_eb_with_coupon():
    r = price_booking(X, PROMOS, "STAGE15", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc))
    assert r.early_bird_poisha == 99900
    assert r.subtotal_poisha == 732600
    assert r.discount_code == "STAGE15"
    assert r.discount_poisha == 60000
    assert r.service_fee_poisha == 15000
    assert r.vat_poisha == 34380
    assert r.payable_poisha == 722000


def test_tc09_x_at_eb_cutoff_group_wins():
    r = price_booking(X, PROMOS, "STAGE15", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc))
    assert r.early_bird_poisha == 0
    assert r.subtotal_poisha == 832500
    assert r.discount_code == "P2_GROUP"
    assert r.discount_poisha == 66600
    assert r.service_fee_poisha == 15000
    assert r.vat_poisha == 39045
    assert r.payable_poisha == 819900


def test_tc10_y_vip_group():
    r = price_booking(Y, PROMOS, "STAGE15", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc))
    assert r.discount_poisha == 168000
    assert r.vat_poisha == 97350
    assert r.payable_poisha == 2044400


def test_tc11_z_below_coupon_min_subtotal():
    r = price_booking(Z, PROMOS, "STAGE15", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc))
    assert r.subtotal_poisha == 448800
    assert r.discount_code == "P2_GROUP"
    assert r.discount_poisha == 35904
    assert r.service_fee_poisha == 10322
    assert r.vat_poisha == 21161
    assert r.payable_poisha == 444400


def test_tc12_net_prices_allocation():
    r = price_booking(X, PROMOS, "STAGE15", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc))
    nets = [x.net_price_poisha for x in r.seats]
    assert nets == [181783, 181784, 103011, 103011, 103011]
    assert sum(nets) == r.subtotal_poisha - r.discount_poisha


def test_tc13_refund_boundary_72h():
    t1 = datetime(2027, 1, 12, 13, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2027, 1, 12, 13, 0, 1, tzinfo=timezone.utc)
    assert refund_for_seat(181783, EVENT_START, t1)[0] + refund_for_seat(103011, EVENT_START, t1)[0] == 256315
    assert refund_for_seat(181783, EVENT_START, t2)[0] + refund_for_seat(103011, EVENT_START, t2)[0] == 142398
