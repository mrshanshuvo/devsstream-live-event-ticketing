"""Part A seat hold engine.

Concurrency guarantees:
1. We lock the ENTIRE row(s) touched by the selection (ORDER BY venue_id, row, number FOR UPDATE)
   inside a single PostgreSQL transaction so concurrent holds in the same row (TC-06: E-1,E-2 vs
   E-4,E-5) serialize and can never create a lonely seat.
2. Consistent lock ordering prevents deadlocks even when seat lists arrive in opposite orders (TC-07).
3. Partial unique constraints on BookingSeat (`uniq_sold_event_seat`, `uniq_held_event_seat`) make
   a double sale mathematically impossible at the database layer (D1).
4. Expired holds are released lazily right inside the hold transaction (TC-14), so they are free
   immediately even when the Celery worker is stopped.
5. `Idempotency-Key` returns the exact same hold on retries / double-clicks (TC-15).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F

from . import clock
from .models import Booking, BookingSeat, Event, Promotion, Seat, SeatEventLog, User
from .pricing import PromotionInput, SeatInput, price_booking


class HoldError(Exception):
    def __init__(self, status_code: int, violations: list[dict], taken_seats: list[str] | None = None):
        super().__init__(str(violations))
        self.status_code = status_code
        self.violations = violations
        self.taken_seats = taken_seats or []


@dataclass(frozen=True)
class HoldResult:
    booking: Booking
    seat_labels: list[str]
    reused: bool = False


def _is_lonely_in_row(row_numbers: list[int], taken_set: set[int], num: int) -> bool:
    """Return True if seat `num` is free and both neighbors are taken or a wall."""
    if num in taken_set:
        return False
    left_taken = (num - 1) not in row_numbers or (num - 1) in taken_set
    right_taken = (num + 1) not in row_numbers or (num + 1) in taken_set
    return left_taken and right_taken


def _lonely_seats_in_row(row_numbers: list[int], taken_set: set[int]) -> set[int]:
    return {n for n in row_numbers if _is_lonely_in_row(row_numbers, taken_set, n)}


def _load_promotions(event: Event) -> list[PromotionInput]:
    promos = Promotion.objects.filter(active=True).filter(event__in=[event]) | Promotion.objects.filter(
        active=True, event__isnull=True
    )
    return [
        PromotionInput(
            code=p.code,
            kind=p.kind,
            percent_bps=p.percent_bps,
            cap_poisha=p.cap_poisha,
            min_subtotal_poisha=p.min_subtotal_poisha,
            min_seats=p.min_seats,
            applies_to_sections=tuple(p.applies_to_sections or ()),
            valid_until=p.valid_until,
            active=p.active,
        )
        for p in promos.distinct()
    ]


def release_expired_holds_for_event(event: Event, now_dt=None) -> list[str]:
    """Expire any HELD booking whose expires_at <= now_dt and release its seats.

    Returns the list of newly freed seat labels.
    """
    now_dt = now_dt or clock.now()
    expired_ids = list(
        Booking.objects.filter(event=event, status=Booking.Status.HELD, expires_at__lte=now_dt)
        .values_list("id", flat=True)
    )
    if not expired_ids:
        return []
    freed_labels = list(
        BookingSeat.objects.filter(booking_id__in=expired_ids, state=BookingSeat.SeatState.HELD)
        .values_list("seat__label", flat=True)
    )
    BookingSeat.objects.filter(booking_id__in=expired_ids, state=BookingSeat.SeatState.HELD).update(
        state=BookingSeat.SeatState.RELEASED
    )
    Booking.objects.filter(id__in=expired_ids, status=Booking.Status.HELD).update(
        status=Booking.Status.EXPIRED, updated_at=now_dt
    )
    return freed_labels


def record_seat_event(event: Event, event_type: str, seat_labels: list[str], extra: dict | None = None) -> dict:
    """Persist a monotonic sequence event and return the WS payload."""
    Event.objects.filter(pk=event.pk).update(version=F("version") + 1)
    event.refresh_from_db(fields=["version"])
    payload = {
        "type": event_type,
        "event_id": event.pk,
        "seq": event.version,
        "seats": seat_labels,
        "server_time": clock.now().isoformat(),
    }
    if extra:
        payload.update(extra)
    SeatEventLog.objects.create(event=event, seq=event.version, payload=payload)
    return payload


def create_hold(
    *,
    event: Event,
    user: User,
    seat_labels: list[str],
    coupon_code: str = "",
    idempotency_key: str | None = None,
    allow_d2_last_two: bool = False,
) -> HoldResult:
    """Atomically validate and hold `seat_labels` for `user` on `event`.

    Raises HoldError with all violations at once (400/422) or 409 listing exact taken seats.
    """
    now_dt = clock.now()
    idem = (idempotency_key or "").strip() or None

    # Deduplicate while preserving input order
    seen: set[str] = set()
    clean_labels: list[str] = []
    for lbl in seat_labels:
        u = lbl.strip().upper()
        if u and u not in seen:
            seen.add(u)
            clean_labels.append(u)

    if not clean_labels:
        raise HoldError(400, [{"rule": "EMPTY_SELECTION", "seats": [], "message": "Select at least one seat."}])

    # Check idempotency key BEFORE seat validation so retries always return the same hold (TC-15).
    if idem:
        existing = Booking.objects.filter(user=user, event=event, idempotency_key=idem).first()
        if existing:
            labels = list(existing.booking_seats.values_list("seat__label", flat=True).order_by("seat__row", "seat__number"))
            return HoldResult(booking=existing, seat_labels=labels, reused=True)

    violations: list[dict] = []

    if len(clean_labels) > event.max_seats_per_booking:
        violations.append({
            "rule": "MAX_SEATS",
            "seats": clean_labels,
            "message": f"At most {event.max_seats_per_booking} seats may be booked at once.",
        })

    # Pre-resolve seat rows to lock deterministically
    req_rows = sorted(
        set(
            Seat.objects.filter(venue=event.venue, label__in=clean_labels).values_list("row", flat=True)
        )
    )
    if not req_rows:
        raise HoldError(404, [{"rule": "UNKNOWN_SEATS", "seats": clean_labels, "message": "No matching seats found."}])

    ws_payload: dict | None = None
    freed_ws_payload: dict | None = None
    try:
        with transaction.atomic():
            # C1 / TC-06 / TC-07: Lock ALL seats in every touched row in deterministic order.
            # This prevents concurrent requests in the same row (E-1,E-2 vs E-4,E-5) from
            # racing to leave E-3 lonely, and avoids deadlocks from reversed seat arrays.
            locked_row_seats = list(
                Seat.objects.select_for_update()
                .filter(venue=event.venue, row__in=req_rows)
                .select_related("section")
                .order_by("row", "number")
            )
            seat_by_label = {s.label.upper(): s for s in locked_row_seats}

            unknown = [lbl for lbl in clean_labels if lbl not in seat_by_label]
            if unknown:
                violations.append({
                    "rule": "UNKNOWN_SEATS",
                    "seats": unknown,
                    "message": f"Unknown seats for this event: {', '.join(unknown)}.",
                })

            # TC-14: Reclaim expired holds immediately even if worker is stopped.
            freed_labels = release_expired_holds_for_event(event, now_dt)
            if freed_labels:
                freed_ws_payload = record_seat_event(event, "SEATS_RELEASED", freed_labels)

            # Re-check idempotency inside the lock for simultaneous double-clicks (TC-15).
            if idem:
                existing = Booking.objects.filter(user=user, event=event, idempotency_key=idem).first()
                if existing:
                    labels = list(existing.booking_seats.values_list("seat__label", flat=True).order_by("seat__row", "seat__number"))
                    return HoldResult(booking=existing, seat_labels=labels, reused=True)

            # Current occupied seats across the touched rows
            active_bseats = list(
                BookingSeat.objects.filter(
                    event=event,
                    seat__in=locked_row_seats,
                    state__in=[BookingSeat.SeatState.HELD, BookingSeat.SeatState.SOLD],
                ).select_related("seat")
            )
            occupied_labels = {bs.seat.label.upper() for bs in active_bseats}
            taken = [lbl for lbl in clean_labels if lbl in occupied_labels]
            if taken:
                # 409 Conflict lists exact taken seats (TC-05).
                raise HoldError(
                    409,
                    [{"rule": "SEAT_TAKEN", "seats": taken, "message": f"Already taken: {', '.join(taken)}."}],
                    taken_seats=taken,
                )

            # Group locked seats by row for lonely-seat rule evaluation
            rows_map: dict[str, list[Seat]] = {}
            for s in locked_row_seats:
                rows_map.setdefault(s.row, []).append(s)

            # Check lonely-seat rule across all touched rows (TC-02, TC-03, TC-04, D2)
            req_set = set(clean_labels)
            if not unknown:
                for row_name, rseats in rows_map.items():
                    nums = [s.number for s in rseats]
                    num_to_lbl = {s.number: s.label.upper() for s in rseats}
                    before_taken = {s.number for s in rseats if s.label.upper() in occupied_labels}
                    after_taken = before_taken | {s.number for s in rseats if s.label.upper() in req_set}

                    lonely_before = _lonely_seats_in_row(nums, before_taken)
                    lonely_after = _lonely_seats_in_row(nums, after_taken)
                    new_lonely = sorted(lonely_after - lonely_before)

                    if new_lonely:
                        # Decision point D2: if enabled and this row has strictly 2 free seats
                        # side-by-side and customer selected 1 of them, allow (never affects TC-02/TC-03).
                        free_before = [n for n in nums if n not in before_taken]
                        if (
                            allow_d2_last_two
                            and len(free_before) == 2
                            and abs(free_before[0] - free_before[1]) == 1
                            and len(new_lonely) == 1
                        ):
                            continue
                        lonely_labels = [num_to_lbl[n] for n in new_lonely]
                        violations.append({
                            "rule": "LONELY_SEAT",
                            "seats": lonely_labels,
                            "message": f"Selection would leave single isolated seat(s): {', '.join(lonely_labels)}.",
                        })

            if violations:
                raise HoldError(400, violations)

            selected_seats = sorted(
                [seat_by_label[lbl] for lbl in clean_labels],
                key=lambda s: (s.row, s.number),
            )
            seat_inputs = [
                SeatInput(
                    label=s.label,
                    row=s.row,
                    number=s.number,
                    section=s.section.name,
                    price_poisha=s.section.price_poisha,
                )
                for s in selected_seats
            ]
            promos = _load_promotions(event)
            price = price_booking(seat_inputs, promos, coupon_code, now_dt)

            payment_ref = f"PAY-{uuid.uuid4().hex[:10].upper()}"
            expires_at = now_dt + timedelta(seconds=event.hold_duration_seconds)

            booking = Booking.objects.create(
                event=event,
                user=user,
                customer_email=user.email,
                status=Booking.Status.HELD,
                coupon_code=(coupon_code or "").strip().upper(),
                payment_ref=payment_ref,
                idempotency_key=idem,
                gross_poisha=price.gross_poisha,
                early_bird_poisha=price.early_bird_poisha,
                subtotal_poisha=price.subtotal_poisha,
                discount_code=price.discount_code,
                discount_poisha=price.discount_poisha,
                service_fee_poisha=price.service_fee_poisha,
                vat_poisha=price.vat_poisha,
                payable_poisha=price.payable_poisha,
                held_at=now_dt,
                expires_at=expires_at,
            )

            bseats = []
            for s, sb in zip(selected_seats, price.seats):
                bseats.append(
                    BookingSeat(
                        booking=booking,
                        event=event,
                        seat=s,
                        section=s.section,
                        state=BookingSeat.SeatState.HELD,
                        unit_gross_poisha=sb.gross_poisha,
                        early_bird_poisha=sb.early_bird_poisha,
                        net_price_poisha=sb.net_price_poisha,
                    )
                )
            BookingSeat.objects.bulk_create(bseats)

            ws_payload = record_seat_event(
                event,
                "SEATS_HELD",
                [s.label for s in selected_seats],
                {"expires_at": expires_at.isoformat()},
            )

    except IntegrityError:
        # Final DB backstop (D1): unique constraint caught a race condition.
        existing = (
            Booking.objects.filter(user=user, event=event, idempotency_key=idem).first() if idem else None
        )
        if existing:
            labels = list(existing.booking_seats.values_list("seat__label", flat=True).order_by("seat__row", "seat__number"))
            return HoldResult(booking=existing, seat_labels=labels, reused=True)
        taken = list(
            BookingSeat.objects.filter(
                event=event,
                seat__label__in=clean_labels,
                state__in=[BookingSeat.SeatState.HELD, BookingSeat.SeatState.SOLD],
            ).values_list("seat__label", flat=True)
        )
        raise HoldError(
            409,
            [{"rule": "SEAT_TAKEN", "seats": taken or clean_labels, "message": f"Already taken: {', '.join(taken or clean_labels)}."}],
            taken_seats=taken or clean_labels,
        )

    # Best-effort broadcast after commit (never breaks hold creation if Redis is down in unit tests)
    if freed_ws_payload:
        _safe_broadcast(event.pk, freed_ws_payload)
    if ws_payload:
        _safe_broadcast(event.pk, ws_payload)

    return HoldResult(booking=booking, seat_labels=[s.label for s in selected_seats], reused=False)


def _safe_broadcast(event_id: int, payload: dict) -> None:
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer:
            async_to_sync(layer.group_send)(f"event_{event_id}", {"type": "seat_update", "payload": payload})
    except Exception:
        pass
