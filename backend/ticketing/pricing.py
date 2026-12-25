"""Pure Part B pricing, discount allocation, and refund engine.

- Zero database calls, zero clock calls (`at` is always passed explicitly).
- All money is integer poisha (1 BDT = 100 poisha).
- Every percentage step rounds half-up to the nearest poisha.
- Only the final `payable` rounds half-up to whole BDT (multiple of 100 poisha).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class SeatInput:
    label: str          # e.g. "C-1"
    row: str            # e.g. "C"
    number: int         # e.g. 1
    section: str        # e.g. "GOLD"
    price_poisha: int   # e.g. 225000 (2,250.00 BDT)


@dataclass(frozen=True)
class PromotionInput:
    code: str
    kind: str  # "EARLY_BIRD" | "GROUP" | "COUPON"
    percent_bps: int  # basis points: 1200 = 12.00%, 800 = 8.00%, 1500 = 15.00%
    cap_poisha: int | None = None
    min_subtotal_poisha: int | None = None
    min_seats: int | None = None
    applies_to_sections: tuple[str, ...] = ()
    valid_until: datetime | None = None
    active: bool = True


@dataclass(frozen=True)
class SeatPriceBreakdown:
    label: str
    section: str
    gross_poisha: int
    early_bird_poisha: int
    after_early_bird_poisha: int
    discount_share_poisha: int
    net_price_poisha: int


@dataclass(frozen=True)
class PriceResult:
    gross_poisha: int
    early_bird_poisha: int
    subtotal_poisha: int
    discount_code: str
    discount_poisha: int
    service_fee_poisha: int
    vat_poisha: int
    payable_poisha: int  # Exact multiple of 100 (whole BDT)
    seats: tuple[SeatPriceBreakdown, ...]


# Service fee constants (configurable via parameters, defaulted to Part B spec)
DEFAULT_FEE_BPS = 250          # 2.5%
DEFAULT_FEE_MIN_POISHA = 4000  # 40 BDT
DEFAULT_FEE_MAX_POISHA = 15000 # 150 BDT
DEFAULT_VAT_BPS = 500          # 5%


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def round_half_up_div(numerator: int, denominator: int) -> int:
    """Exact integer half-up division for non-negative integers (never floats)."""
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    q, r = divmod(numerator, denominator)
    if r * 2 >= denominator:
        return q + 1
    return q


def pct_half_up(amount_poisha: int, bps: int) -> int:
    """Compute `amount_poisha * bps / 10_000` rounded half-up to integer poisha."""
    return round_half_up_div(amount_poisha * bps, 10_000)


def round_poisha_to_whole_bdt(amount_poisha: int) -> int:
    """Round integer poisha half-up to whole BDT (multiple of 100 poisha)."""
    return round_half_up_div(amount_poisha, 100) * 100


def _allocate_discount(
    seat_after_eb: list[tuple[SeatInput, int, int]],
    subtotal_poisha: int,
    discount_poisha: int,
) -> list[int]:
    """Split `discount_poisha` proportionally across seats using largest-remainder.

    Tie-break: earlier seat by (row, number).
    Guarantees sum(net_prices) == subtotal_poisha - discount_poisha exactly.
    """
    n = len(seat_after_eb)
    if n == 0 or discount_poisha == 0 or subtotal_poisha == 0:
        return [0] * n

    floors: list[int] = []
    remainders: list[tuple[int, str, int, int]] = []  # (-rem, row, number, idx)
    for idx, (seat, _eb, after_eb) in enumerate(seat_after_eb):
        num = discount_poisha * after_eb
        q, rem = divmod(num, subtotal_poisha)
        floors.append(q)
        remainders.append((-rem, seat.row, seat.number, idx))

    leftover = discount_poisha - sum(floors)
    remainders.sort()
    for k in range(leftover):
        floors[remainders[k][3]] += 1
    return floors


def price_booking(
    seats: list[SeatInput],
    promotions: list[PromotionInput],
    coupon: str | None,
    at: datetime,
    *,
    fee_bps: int = DEFAULT_FEE_BPS,
    fee_min_poisha: int = DEFAULT_FEE_MIN_POISHA,
    fee_max_poisha: int = DEFAULT_FEE_MAX_POISHA,
    vat_bps: int = DEFAULT_VAT_BPS,
) -> PriceResult:
    """Compute exact integer-poisha booking pricing locked at server time `at`."""
    at_utc = _ensure_utc(at)
    coupon_norm = (coupon or "").strip().upper()

    # Step 1: Gross
    gross_poisha = sum(s.price_poisha for s in seats)

    # Step 2: Early bird (per seat)
    eb_promos = [
        p for p in promotions
        if p.active and p.kind == "EARLY_BIRD" and (p.valid_until is None or at_utc < _ensure_utc(p.valid_until))
    ]
    seat_after_eb: list[tuple[SeatInput, int, int]] = []
    total_eb = 0
    for seat in seats:
        seat_eb = 0
        for p in eb_promos:
            if not p.applies_to_sections or seat.section in p.applies_to_sections:
                cand = pct_half_up(seat.price_poisha, p.percent_bps)
                if cand > seat_eb:
                    seat_eb = cand
        after_eb = seat.price_poisha - seat_eb
        total_eb += seat_eb
        seat_after_eb.append((seat, seat_eb, after_eb))

    subtotal_poisha = gross_poisha - total_eb

    # Step 3: Booking discount (only one applies: largest wins; tie -> P2 GROUP)
    best_group = ("", 0)
    for p in promotions:
        if not p.active or p.kind != "GROUP":
            continue
        if p.valid_until is not None and at_utc >= _ensure_utc(p.valid_until):
            continue
        if p.min_seats is not None and len(seats) < p.min_seats:
            continue
        if p.min_subtotal_poisha is not None and subtotal_poisha < p.min_subtotal_poisha:
            continue
        amt = pct_half_up(subtotal_poisha, p.percent_bps)
        if p.cap_poisha is not None:
            amt = min(amt, p.cap_poisha)
        if amt > best_group[1]:
            best_group = (p.code, amt)

    best_coupon = ("", 0)
    if coupon_norm:
        for p in promotions:
            if not p.active or p.kind != "COUPON":
                continue
            if p.code.upper() != coupon_norm:
                continue
            if p.valid_until is not None and at_utc >= _ensure_utc(p.valid_until):
                continue
            if p.min_seats is not None and len(seats) < p.min_seats:
                continue
            if p.min_subtotal_poisha is not None and subtotal_poisha < p.min_subtotal_poisha:
                continue
            amt = pct_half_up(subtotal_poisha, p.percent_bps)
            if p.cap_poisha is not None:
                amt = min(amt, p.cap_poisha)
            if amt > best_coupon[1]:
                best_coupon = (p.code, amt)

    # Tie-breaker: GROUP (P2) wins when coupon == group
    if best_coupon[1] > best_group[1]:
        discount_code, discount_poisha = best_coupon
    else:
        discount_code, discount_poisha = best_group

    # Step 4: Service fee = 2.5% of (subtotal - discount), clamped [40 BDT, 150 BDT]
    taxable_base = subtotal_poisha - discount_poisha
    raw_fee = pct_half_up(taxable_base, fee_bps)
    service_fee_poisha = max(fee_min_poisha, min(fee_max_poisha, raw_fee))

    # Step 5: VAT = 5% of (subtotal - discount + service fee)
    vat_poisha = pct_half_up(taxable_base + service_fee_poisha, vat_bps)

    # Step 6: Payable rounded half-up to whole BDT
    raw_payable = taxable_base + service_fee_poisha + vat_poisha
    payable_poisha = round_poisha_to_whole_bdt(raw_payable)

    # Net price per seat via largest remainder (tie: earlier row, number)
    shares = _allocate_discount(seat_after_eb, subtotal_poisha, discount_poisha)
    seat_breakdowns = tuple(
        SeatPriceBreakdown(
            label=seat.label,
            section=seat.section,
            gross_poisha=seat.price_poisha,
            early_bird_poisha=eb,
            after_early_bird_poisha=after_eb,
            discount_share_poisha=share,
            net_price_poisha=after_eb - share,
        )
        for (seat, eb, after_eb), share in zip(seat_after_eb, shares)
    )

    return PriceResult(
        gross_poisha=gross_poisha,
        early_bird_poisha=total_eb,
        subtotal_poisha=subtotal_poisha,
        discount_code=discount_code,
        discount_poisha=discount_poisha,
        service_fee_poisha=service_fee_poisha,
        vat_poisha=vat_poisha,
        payable_poisha=payable_poisha,
        seats=seat_breakdowns,
    )


def refund_for_seat(net_price_poisha: int, event_starts_at: datetime, cancelled_at: datetime) -> tuple[int, str]:
    """Compute exact refund in poisha for one seat and the tier label.

    - >= 72 hours before event start: 90%
    - >= 24 hours before event start: 50%
    - < 24 hours before event start: 0%
    Service fee and VAT are never refunded.
    """
    starts_utc = _ensure_utc(event_starts_at)
    cancel_utc = _ensure_utc(cancelled_at)
    delta = starts_utc - cancel_utc
    if delta >= timedelta(hours=72):
        return pct_half_up(net_price_poisha, 9000), "90% (>=72h)"
    if delta >= timedelta(hours=24):
        return pct_half_up(net_price_poisha, 5000), "50% (>=24h)"
    return 0, "0% (<24h)"


def format_bdt(poisha: int) -> str:
    """Format integer poisha as BDT string with 2 decimals (e.g. '7,220.00')."""
    d = (Decimal(poisha) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{d:,.2f}"
