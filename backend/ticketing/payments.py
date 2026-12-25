"""Part C payment webhook signature verification, idempotent processing, and refunds."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from django.conf import settings
from django.db import IntegrityError, transaction

from . import clock
from .holds import _safe_broadcast, record_seat_event
from .models import Booking, BookingSeat, Payment, Ticket, WebhookEvent
from .pricing import refund_for_seat

WEBHOOK_MAX_SKEW_SECONDS = 300  # 5 minutes


def compute_webhook_signature(secret: str, timestamp: str | int, raw_body: bytes | str) -> str:
    """Compute hex HMAC-SHA256 of `{timestamp}.{raw_body}` with `secret` (Appendix C)."""
    raw_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    message = f"{timestamp}.".encode("utf-8") + raw_bytes
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    secret: str,
    timestamp_header: str,
    signature_header: str,
    raw_body: bytes,
    now_dt: datetime | None = None,
) -> tuple[bool, str]:
    """Verify HMAC signature over exact raw request body and +/- 5 min timestamp skew."""
    if not timestamp_header or not signature_header:
        return False, "missing_headers"
    try:
        ts_int = int(timestamp_header)
    except ValueError:
        return False, "invalid_timestamp"

    now_dt = now_dt or clock.now()
    skew = abs(now_dt.timestamp() - ts_int)
    if skew > WEBHOOK_MAX_SKEW_SECONDS:
        return False, "timestamp_expired"

    expected = compute_webhook_signature(secret, timestamp_header, raw_body)
    if not hmac.compare_digest(expected, signature_header.strip()):
        return False, "bad_signature"
    return True, "ok"


@dataclass(frozen=True)
class WebhookOutcome:
    http_status: int
    outcome: str
    booking_status: str = ""
    enqueue_tickets: bool = False
    booking_id: str = ""


def process_payment_webhook(
    *,
    raw_body: bytes,
    timestamp_header: str,
    signature_header: str,
    secret: str | None = None,
) -> WebhookOutcome:
    """Persist every webhook event (append-only) and apply payment transitions safely."""
    secret = secret or settings.PAYMENT_WEBHOOK_SECRET
    now_dt = clock.now()

    valid, reason = verify_webhook_signature(secret, timestamp_header, signature_header, raw_body, now_dt)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        payload = {}

    event_id = str(payload.get("event_id", ""))
    event_type = str(payload.get("type", ""))
    payment_ref = str(payload.get("payment_ref", ""))
    amount_bdt = payload.get("amount")

    # Always append the raw webhook event — nothing is deleted (Part C).
    wh = WebhookEvent.objects.create(
        event_id=event_id or "unknown",
        event_type=event_type or "unknown",
        payment_ref=payment_ref or "unknown",
        amount_bdt=amount_bdt if isinstance(amount_bdt, int) else None,
        timestamp_header=timestamp_header or "",
        signature_header=signature_header or "",
        raw_body=raw_body.decode("utf-8", errors="replace"),
        signature_valid=valid,
        processed=False,
        outcome=reason if not valid else "",
        received_at=now_dt,
    )

    if not valid:
        return WebhookOutcome(http_status=400, outcome=reason)

    if not event_id or not payment_ref or not event_type:
        wh.outcome = "invalid_payload"
        wh.save(update_fields=["outcome"])
        return WebhookOutcome(http_status=400, outcome="invalid_payload")

    ws_payload: dict | None = None
    event_pk: int | None = None
    enqueue_tickets = False
    booking_id = ""
    booking_status = ""
    outcome = ""

    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related("event")
            .filter(payment_ref=payment_ref)
            .first()
        )
        if not booking:
            wh.outcome = "booking_not_found"
            wh.processed = True
            wh.save(update_fields=["outcome", "processed"])
            return WebhookOutcome(http_status=404, outcome="booking_not_found")

        event_pk = booking.event_id
        booking_id = str(booking.id)

        # Duplicate event delivery (TC-16): idempotent no-op
        if Payment.objects.filter(gateway_event_id=event_id).exists():
            wh.outcome = "duplicate_event"
            wh.processed = True
            wh.save(update_fields=["outcome", "processed"])
            return WebhookOutcome(
                http_status=200,
                outcome="duplicate_event",
                booking_status=booking.status,
                booking_id=booking_id,
            )

        expected_bdt = booking.payable_poisha // 100

        if event_type == "payment.failed":
            # Out-of-order (TC-17): never downgrade a PAID booking on a late failure!
            if booking.status in (
                Booking.Status.PAID,
                Booking.Status.PARTIALLY_REFUNDED,
                Booking.Status.REFUNDED,
                Booking.Status.NEEDS_REFUND,
            ):
                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    gateway_event_id=event_id,
                    amount_bdt=int(amount_bdt or 0),
                    status=Payment.Status.FAILED,
                    note="Ignored late payment.failed because booking is already paid/settled.",
                )
                outcome = "ignored_late_failure"
            else:
                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    gateway_event_id=event_id,
                    amount_bdt=int(amount_bdt or 0),
                    status=Payment.Status.FAILED,
                )
                if booking.status == Booking.Status.HELD:
                    booking.status = Booking.Status.PAYMENT_FAILED
                    booking.save(update_fields=["status", "updated_at"])
                    released = list(
                        booking.booking_seats.filter(state=BookingSeat.SeatState.HELD).values_list("seat__label", flat=True)
                    )
                    booking.booking_seats.filter(state=BookingSeat.SeatState.HELD).update(
                        state=BookingSeat.SeatState.RELEASED
                    )
                    if released:
                        ws_payload = record_seat_event(booking.event, "SEATS_RELEASED", released)
                outcome = "payment_failed"
            booking_status = booking.status

        elif event_type == "payment.succeeded":
            # Already paid -> ignore duplicate success event safely
            if booking.status in (Booking.Status.PAID, Booking.Status.PARTIALLY_REFUNDED, Booking.Status.REFUNDED):
                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    gateway_event_id=event_id,
                    amount_bdt=int(amount_bdt or 0),
                    status=Payment.Status.SUCCEEDED,
                    note="Duplicate payment.succeeded for already paid booking.",
                )
                outcome = "already_paid"
                booking_status = booking.status
            elif not isinstance(amount_bdt, int) or amount_bdt != expected_bdt:
                # Amount mismatch guard (Part C)
                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    gateway_event_id=event_id,
                    amount_bdt=int(amount_bdt) if isinstance(amount_bdt, (int, float)) else 0,
                    status=Payment.Status.AMOUNT_MISMATCH,
                    note=f"Expected {expected_bdt} BDT, received {amount_bdt}.",
                )
                booking.status = Booking.Status.AMOUNT_MISMATCH
                booking.save(update_fields=["status", "updated_at"])
                outcome = "amount_mismatch"
                booking_status = booking.status
            else:
                # Confirm seats atomically (handles D3 / TC-18 late payment after hold expiry!)
                bseats = list(booking.booking_seats.select_related("seat").order_by("seat__row", "seat__number"))
                seat_ids = [bs.seat_id for bs in bseats]

                # Check if any other booking currently HOLDS or SOLD these seats
                conflict = BookingSeat.objects.filter(
                    event=booking.event,
                    seat_id__in=seat_ids,
                    state__in=[BookingSeat.SeatState.HELD, BookingSeat.SeatState.SOLD],
                ).exclude(booking=booking).exists()

                if conflict:
                    # TC-18: someone else bought/holds the seats -> preserve new owner, mark NEEDS_REFUND.
                    Payment.objects.create(
                        booking=booking,
                        payment_ref=payment_ref,
                        gateway_event_id=event_id,
                        amount_bdt=amount_bdt,
                        status=Payment.Status.NEEDS_REFUND,
                        note="Late payment after hold expired; seats already held/sold to another customer.",
                    )
                    booking.status = Booking.Status.NEEDS_REFUND
                    booking.save(update_fields=["status", "updated_at"])
                    outcome = "needs_refund_seats_taken"
                    booking_status = booking.status
                else:
                    # Seats are ours (or still free after expiry -> D3 reclaims them safely!)
                    try:
                        with transaction.atomic():
                            BookingSeat.objects.filter(booking=booking).update(state=BookingSeat.SeatState.SOLD)
                            Payment.objects.create(
                                booking=booking,
                                payment_ref=payment_ref,
                                gateway_event_id=event_id,
                                amount_bdt=amount_bdt,
                                status=Payment.Status.SUCCEEDED,
                            )
                            booking.status = Booking.Status.PAID
                            booking.paid_at = now_dt
                            booking.save(update_fields=["status", "paid_at", "updated_at"])
                        sold_labels = [bs.seat.label for bs in bseats]
                        ws_payload = record_seat_event(booking.event, "SEATS_SOLD", sold_labels)
                        outcome = "paid"
                        booking_status = booking.status
                        enqueue_tickets = True
                    except IntegrityError:
                        Payment.objects.create(
                            booking=booking,
                            payment_ref=payment_ref,
                            gateway_event_id=event_id,
                            amount_bdt=amount_bdt,
                            status=Payment.Status.NEEDS_REFUND,
                            note="Seat conflict caught by DB unique constraint during late payment.",
                        )
                        booking.status = Booking.Status.NEEDS_REFUND
                        booking.save(update_fields=["status", "updated_at"])
                        outcome = "needs_refund_db_conflict"
                        booking_status = booking.status
        else:
            outcome = "ignored_unknown_type"
            booking_status = booking.status

        wh.processed = True
        wh.outcome = outcome
        wh.save(update_fields=["processed", "outcome"])

    if ws_payload and event_pk is not None:
        _safe_broadcast(event_pk, ws_payload)

    if enqueue_tickets and booking_id:
        # Ensure tickets exist cleanly even if Celery is momentarily unreachable.
        try:
            from .tasks import generate_tickets_for_booking
            generate_tickets_for_booking.delay(booking_id)
        except Exception:
            generate_tickets_sync(booking_id)

    return WebhookOutcome(
        http_status=200,
        outcome=outcome,
        booking_status=booking_status,
        enqueue_tickets=enqueue_tickets,
        booking_id=booking_id,
    )


def generate_tickets_sync(booking_id: str) -> int:
    """Idempotently issue exactly one Ticket per SOLD BookingSeat (safe to run twice)."""
    created = 0
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(id=booking_id).first()
        if not booking or booking.status not in (Booking.Status.PAID, Booking.Status.PARTIALLY_REFUNDED):
            return 0
        sold_seats = list(
            booking.booking_seats.filter(state=BookingSeat.SeatState.SOLD).select_related("seat")
        )
        for bs in sold_seats:
            code = f"TKT-{booking.payment_ref.replace('PAY-', '')}-{bs.seat.label}"
            _, was_created = Ticket.objects.get_or_create(
                booking_seat=bs,
                defaults={
                    "booking": booking,
                    "seat_label": bs.seat.label,
                    "code": code,
                },
            )
            if was_created:
                created += 1
        if not booking.tickets_generated_at:
            booking.tickets_generated_at = clock.now()
            booking.save(update_fields=["tickets_generated_at", "updated_at"])
    return created


def cancel_booking_seats(booking: Booking, seat_labels: list[str], cancelled_at: datetime | None = None) -> dict:
    """Cancel one or more SOLD seats of a PAID/PARTIALLY_REFUNDED booking and compute exact refunds."""
    now_dt = cancelled_at or clock.now()
    want = {s.strip().upper() for s in seat_labels if s.strip()}
    if not want:
        raise ValueError("Specify at least one seat to cancel.")

    ws_payload = None
    refunded_details = []
    total_refund = 0

    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related("event").get(pk=booking.pk)
        if booking.status not in (Booking.Status.PAID, Booking.Status.PARTIALLY_REFUNDED):
            raise ValueError(f"Cannot cancel seats when booking status is {booking.status}.")

        sold_seats = list(
            booking.booking_seats.filter(state=BookingSeat.SeatState.SOLD, seat__label__in=want)
            .select_related("seat")
            .order_by("seat__row", "seat__number")
        )
        if not sold_seats:
            raise ValueError("None of the requested seats are active on this booking.")

        for bs in sold_seats:
            ref_poisha, tier = refund_for_seat(bs.net_price_poisha, booking.event.starts_at, now_dt)
            bs.state = BookingSeat.SeatState.CANCELLED
            bs.refund_poisha = ref_poisha
            bs.cancelled_at = now_dt
            bs.save(update_fields=["state", "refund_poisha", "cancelled_at"])
            Ticket.objects.filter(booking_seat=bs).delete()
            total_refund += ref_poisha
            refunded_details.append({"seat": bs.seat.label, "refund_poisha": ref_poisha, "tier": tier})

        booking.refunded_poisha += total_refund
        remaining_sold = booking.booking_seats.filter(state=BookingSeat.SeatState.SOLD).exists()
        booking.status = Booking.Status.PARTIALLY_REFUNDED if remaining_sold else Booking.Status.REFUNDED
        booking.save(update_fields=["refunded_poisha", "status", "updated_at"])

        freed = [d["seat"] for d in refunded_details]
        ws_payload = record_seat_event(booking.event, "SEATS_RELEASED", freed)

    if ws_payload:
        _safe_broadcast(booking.event_id, ws_payload)

    return {
        "booking_status": booking.status,
        "refunded_seats": refunded_details,
        "total_refund_poisha": total_refund,
    }
