"""REST API views for Live Event Ticketing Platform."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from django.conf import settings
from django.core.cache import cache
from django.db.models import Prefetch
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from . import clock
from .holds import HoldError, _load_promotions, create_hold, release_expired_holds_for_event
from .models import Booking, BookingSeat, Event, Seat, Ticket, User
from .payments import (
    cancel_booking_seats,
    compute_webhook_signature,
    process_payment_webhook,
)
from .permissions import IsOrganizer
from .pricing import SeatInput, price_booking
from .reports import bookings_list_report, occupancy_report, revenue_report


def _serialize_booking(booking: Booking) -> dict:
    bseats = list(
        booking.booking_seats.select_related("seat", "section").order_by("seat__row", "seat__number")
    )
    tickets = list(booking.tickets.all().order_by("seat_label"))
    return {
        "id": str(booking.id),
        "event_id": booking.event_id,
        "event_title": booking.event.title,
        "event_starts_at": booking.event.starts_at.isoformat(),
        "customer_email": booking.customer_email,
        "status": booking.status,
        "payment_ref": booking.payment_ref,
        "coupon_code": booking.coupon_code,
        "discount_code": booking.discount_code,
        "gross_poisha": booking.gross_poisha,
        "early_bird_poisha": booking.early_bird_poisha,
        "subtotal_poisha": booking.subtotal_poisha,
        "discount_poisha": booking.discount_poisha,
        "service_fee_poisha": booking.service_fee_poisha,
        "vat_poisha": booking.vat_poisha,
        "payable_poisha": booking.payable_poisha,
        "refunded_poisha": booking.refunded_poisha,
        "held_at": booking.held_at.isoformat(),
        "expires_at": booking.expires_at.isoformat(),
        "paid_at": booking.paid_at.isoformat() if booking.paid_at else None,
        "server_time": clock.now().isoformat(),
        "seats": [
            {
                "label": bs.seat.label,
                "row": bs.seat.row,
                "number": bs.seat.number,
                "section": bs.section.name,
                "state": bs.state,
                "unit_gross_poisha": bs.unit_gross_poisha,
                "early_bird_poisha": bs.early_bird_poisha,
                "net_price_poisha": bs.net_price_poisha,
                "refund_poisha": bs.refund_poisha,
            }
            for bs in bseats
        ],
        "tickets": [
            {
                "id": str(t.id),
                "code": t.code,
                "seat_label": t.seat_label,
                "issued_at": t.issued_at.isoformat(),
            }
            for t in tickets
        ],
    }


def _check_hold_rate_limit(user_id: int) -> bool:
    """Simple Redis-backed sliding minute limiter per account (Part E)."""
    limit = getattr(settings, "HOLD_RATE_LIMIT_PER_MIN", 30)
    bucket = int(time.time()) // 60
    key = f"rl:hold:{user_id}:{bucket}"
    try:
        current = cache.get(key)
        if current is None:
            cache.set(key, 1, timeout=70)
            return True
        if int(current) >= limit:
            return False
        cache.incr(key)
        return True
    except Exception:
        # Fail open if cache is unreachable in isolated unit test
        return True


# ---------------- Health & Auth ----------------

@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def health(request):
    return Response({"status": "ok", "server_time": clock.now().isoformat()})


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def register(request):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""
    if not email or len(password) < 8:
        return Response({"error": "Valid email and password (min 8 chars) required."}, status=400)
    if User.objects.filter(email=email).exists():
        return Response({"error": "An account with this email already exists."}, status=409)
    user = User.objects.create_user(email=email, password=password, role=User.Role.CUSTOMER)
    refresh = RefreshToken.for_user(user)
    return Response(
        {
            "user": {"id": user.id, "email": user.email, "role": user.role},
            "access": str(refresh.access_token),
            "refresh": str(refresh),
        },
        status=201,
    )


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def login(request):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""
    user = User.objects.filter(email=email).first()
    if not user or not user.check_password(password):
        return Response({"error": "Invalid credentials."}, status=401)
    refresh = RefreshToken.for_user(user)
    return Response(
        {
            "user": {"id": user.id, "email": user.email, "role": user.role},
            "access": str(refresh.access_token),
            "refresh": str(refresh),
        }
    )


@api_view(["GET"])
def me(request):
    u = request.user
    return Response({"id": u.id, "email": u.email, "role": u.role, "server_time": clock.now().isoformat()})


# ---------------- Events & Seat Map ----------------

@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def list_events(request):
    qs = Event.objects.select_related("venue").order_by("starts_at")
    if request.user.is_authenticated and request.user.role == "organizer":
        if request.GET.get("mine") == "true":
            qs = qs.filter(organizer=request.user)
    data = [
        {
            "id": e.id,
            "title": e.title,
            "venue": e.venue.name,
            "city": e.venue.city,
            "starts_at": e.starts_at.isoformat(),
            "max_seats_per_booking": e.max_seats_per_booking,
            "hold_duration_seconds": e.hold_duration_seconds,
            "version": e.version,
        }
        for e in qs
    ]
    return Response({"events": data, "server_time": clock.now().isoformat()})


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def event_seats(request, event_id: int):
    event = Event.objects.select_related("venue").filter(pk=event_id).first()
    if not event:
        return Response({"error": "Event not found."}, status=404)

    now_dt = clock.now()
    # Lazily expire holds so the seat map is always accurate even with the worker stopped.
    release_expired_holds_for_event(event, now_dt)

    seats = list(Seat.objects.filter(venue=event.venue).select_related("section").order_by("row", "number"))
    active_map: dict[int, tuple[str, int, str]] = {}
    for seat_id, st, uid, exp in (
        BookingSeat.objects.filter(
            event=event, state__in=[BookingSeat.SeatState.HELD, BookingSeat.SeatState.SOLD]
        )
        .select_related("booking")
        .values_list("seat_id", "state", "booking__user_id", "booking__expires_at")
    ):
        active_map[seat_id] = (st, uid, exp.isoformat() if exp else "")

    user_id = request.user.id if request.user.is_authenticated else None
    sections_seen: dict[str, dict] = {}
    seat_items = []
    for s in seats:
        sec_name = s.section.name
        if sec_name not in sections_seen:
            sections_seen[sec_name] = {
                "name": sec_name,
                "price_poisha": s.section.price_poisha,
                "sort_order": s.section.sort_order,
            }
        info = active_map.get(s.id)
        if not info:
            st = "FREE"
            mine = False
            exp = None
        else:
            st, uid, exp = info
            mine = user_id is not None and uid == user_id
        seat_items.append(
            {
                "id": s.id,
                "label": s.label,
                "row": s.row,
                "number": s.number,
                "section": sec_name,
                "price_poisha": s.section.price_poisha,
                "state": st,
                "mine": mine,
                "expires_at": exp if st == "HELD" else None,
            }
        )

    return Response(
        {
            "event": {
                "id": event.id,
                "title": event.title,
                "venue": event.venue.name,
                "starts_at": event.starts_at.isoformat(),
                "max_seats_per_booking": event.max_seats_per_booking,
                "hold_duration_seconds": event.hold_duration_seconds,
                "version": event.version,
            },
            "server_time": now_dt.isoformat(),
            "sections": sorted(sections_seen.values(), key=lambda x: (x["sort_order"], x["name"])),
            "seats": seat_items,
        }
    )


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def price_preview(request, event_id: int):
    event = Event.objects.select_related("venue").filter(pk=event_id).first()
    if not event:
        return Response({"error": "Event not found."}, status=404)
    labels = [str(s).strip().upper() for s in (request.data.get("seats") or []) if str(s).strip()]
    coupon = request.data.get("coupon") or ""
    seats = list(Seat.objects.filter(venue=event.venue, label__in=labels).select_related("section").order_by("row", "number"))
    inputs = [SeatInput(s.label, s.row, s.number, s.section.name, s.section.price_poisha) for s in seats]
    res = price_booking(inputs, _load_promotions(event), coupon, clock.now())
    return Response(
        {
            "gross_poisha": res.gross_poisha,
            "early_bird_poisha": res.early_bird_poisha,
            "subtotal_poisha": res.subtotal_poisha,
            "discount_code": res.discount_code,
            "discount_poisha": res.discount_poisha,
            "service_fee_poisha": res.service_fee_poisha,
            "vat_poisha": res.vat_poisha,
            "payable_poisha": res.payable_poisha,
            "server_time": clock.now().isoformat(),
        }
    )


# ---------------- Part A: Holds ----------------

@api_view(["POST"])
def create_hold_view(request):
    if not _check_hold_rate_limit(request.user.id):
        return Response({"error": "Rate limit exceeded. Try again in a minute."}, status=429)

    event_id = request.data.get("event_id")
    seats = request.data.get("seats") or []
    coupon = request.data.get("coupon") or ""
    idem = request.headers.get("Idempotency-Key") or request.data.get("idempotency_key")

    event = Event.objects.select_related("venue").filter(pk=event_id).first()
    if not event:
        return Response({"error": "Event not found."}, status=404)

    try:
        res = create_hold(
            event=event,
            user=request.user,
            seat_labels=[str(x) for x in seats],
            coupon_code=str(coupon),
            idempotency_key=idem,
        )
    except HoldError as e:
        payload = {"violations": e.violations}
        if e.taken_seats:
            payload["taken_seats"] = e.taken_seats
        return Response(payload, status=e.status_code)

    return Response(
        {
            "booking": _serialize_booking(res.booking),
            "reused": res.reused,
        },
        status=200 if res.reused else 201,
    )


# ---------------- Bookings & Refunds ----------------

@api_view(["GET"])
def my_bookings(request):
    qs = (
        Booking.objects.filter(user=request.user)
        .select_related("event")
        .order_by("-created_at")[:50]
    )
    return Response({"bookings": [_serialize_booking(b) for b in qs], "server_time": clock.now().isoformat()})


@api_view(["GET"])
def booking_detail(request, booking_id: str):
    try:
        uid = uuid.UUID(str(booking_id))
    except ValueError:
        return Response({"error": "Booking not found."}, status=404)
    booking = Booking.objects.select_related("event").filter(pk=uid).first()
    # Part E / TC-20: another customer's booking MUST answer 404 (not 403).
    if not booking:
        return Response({"error": "Booking not found."}, status=404)
    if request.user.role == "organizer":
        if booking.event.organizer_id != request.user.id:
            return Response({"error": "Booking not found."}, status=404)
    elif booking.user_id != request.user.id:
        return Response({"error": "Booking not found."}, status=404)
    return Response({"booking": _serialize_booking(booking)})


@api_view(["POST"])
def cancel_seats_view(request, booking_id: str):
    try:
        uid = uuid.UUID(str(booking_id))
    except ValueError:
        return Response({"error": "Booking not found."}, status=404)
    booking = Booking.objects.select_related("event").filter(pk=uid, user=request.user).first()
    if not booking:
        return Response({"error": "Booking not found."}, status=404)
    seat_labels = request.data.get("seats") or []
    try:
        result = cancel_booking_seats(booking, [str(x) for x in seat_labels])
    except ValueError as e:
        return Response({"error": str(e)}, status=400)
    booking.refresh_from_db()
    return Response({"result": result, "booking": _serialize_booking(booking)})


# ---------------- Part C: Payment Webhook & Fake Gateway ----------------

@csrf_exempt
def payment_webhook_view(request):
    if request.method != "POST":
        return HttpResponse(status=405)
    raw_body = request.body
    ts_hdr = request.headers.get("X-Timestamp", "")
    sig_hdr = request.headers.get("X-Signature", "")
    outcome = process_payment_webhook(
        raw_body=raw_body,
        timestamp_header=ts_hdr,
        signature_header=sig_hdr,
    )
    return HttpResponse(
        json.dumps({"outcome": outcome.outcome, "booking_status": outcome.booking_status}),
        content_type="application/json",
        status=outcome.http_status,
    )


def _send_fake_webhook(payload_dict: dict, delay_seconds: float = 0.0, override_ts: int | None = None) -> dict:
    raw = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
    ts = override_ts if override_ts is not None else int(clock.now().timestamp())
    sig = compute_webhook_signature(settings.PAYMENT_WEBHOOK_SECRET, ts, raw)

    if delay_seconds > 0:
        def _later():
            time.sleep(delay_seconds)
            process_payment_webhook(raw_body=raw, timestamp_header=str(int(clock.now().timestamp())), signature_header=compute_webhook_signature(settings.PAYMENT_WEBHOOK_SECRET, int(clock.now().timestamp()), raw))
        threading.Thread(target=_later, daemon=True).start()
        return {"scheduled_in_seconds": delay_seconds, "event_id": payload_dict["event_id"]}

    out = process_payment_webhook(raw_body=raw, timestamp_header=str(ts), signature_header=sig)
    return {"outcome": out.outcome, "booking_status": out.booking_status, "event_id": payload_dict["event_id"]}


@api_view(["POST"])
def fake_gateway_pay(request):
    """Appendix C fake payment gateway simulator.

    mode: "succeed" | "fail" | "duplicate" | "late"
    """
    payment_ref = (request.data.get("payment_ref") or "").strip()
    mode = (request.data.get("mode") or "succeed").strip().lower()
    booking = Booking.objects.filter(payment_ref=payment_ref, user=request.user).first()
    if not booking:
        return Response({"error": "Booking not found."}, status=404)

    amount_bdt = booking.payable_poisha // 100
    evt_id = f"evt_{uuid.uuid4().hex[:10]}"
    evt_type = "payment.failed" if mode == "fail" else "payment.succeeded"
    payload = {
        "event_id": evt_id,
        "type": evt_type,
        "payment_ref": booking.payment_ref,
        "amount": amount_bdt,
    }

    if mode == "duplicate":
        r1 = _send_fake_webhook(payload)
        r2 = _send_fake_webhook(payload)
        return Response({"mode": mode, "results": [r1, r2]})

    if mode == "late":
        # Fast-forward demo option: simulate expiry + delayed webhook in background (or 3s demo flag)
        skip_wait = bool(request.data.get("skip_wait", False))
        delay = 0 if skip_wait else 540  # 9 minutes
        if skip_wait:
            # Force hold expiry to demonstrate late-payment handling immediately
            Booking.objects.filter(pk=booking.pk, status=Booking.Status.HELD).update(
                expires_at=clock.now() - timedelta(minutes=1)
            )
            release_expired_holds_for_event(booking.event, clock.now())
            r = _send_fake_webhook(payload)
            return Response({"mode": mode, "result": r, "note": "Simulated 9-minute late webhook."})
        r = _send_fake_webhook(payload, delay_seconds=delay)
        return Response({"mode": mode, "result": r})

    r = _send_fake_webhook(payload)
    return Response({"mode": mode, "result": r})


# ---------------- Part F: Organizer Reports ----------------

def _parse_date(val: str | None, fallback: date) -> date:
    if not val:
        return fallback
    try:
        return date.fromisoformat(val.strip())
    except ValueError:
        return fallback


def _get_organizer_event(request, event_id: int) -> Event | None:
    return Event.objects.filter(pk=event_id, organizer=request.user).first()


@api_view(["GET"])
@permission_classes([IsOrganizer])
def report_revenue(request, event_id: int):
    event = _get_organizer_event(request, event_id)
    if not event:
        return Response({"error": "Event not found."}, status=404)
    today = clock.now_dhaka().date()
    start = _parse_date(request.GET.get("start"), today - timedelta(days=30))
    end = _parse_date(request.GET.get("end"), today + timedelta(days=1))
    return Response(revenue_report(event, start, end))


@api_view(["GET"])
@permission_classes([IsOrganizer])
def report_occupancy(request, event_id: int):
    event = _get_organizer_event(request, event_id)
    if not event:
        return Response({"error": "Event not found."}, status=404)
    return Response(occupancy_report(event))


@api_view(["GET"])
@permission_classes([IsOrganizer])
def report_bookings(request, event_id: int):
    event = _get_organizer_event(request, event_id)
    if not event:
        return Response({"error": "Event not found."}, status=404)
    data = bookings_list_report(
        event,
        email=request.GET.get("email", ""),
        status=request.GET.get("status", ""),
        limit=int(request.GET.get("limit", "25")),
        cursor_held_at=request.GET.get("cursor_held_at", ""),
        cursor_id=request.GET.get("cursor_id", ""),
    )
    return Response(data)


@api_view(["GET"])
@permission_classes([IsOrganizer])
def report_anomalies(request, event_id: int):
    """Surface AMOUNT_MISMATCH and NEEDS_REFUND bookings so organizers can act."""
    event = _get_organizer_event(request, event_id)
    if not event:
        return Response({"error": "Event not found."}, status=404)
    qs = (
        Booking.objects.filter(
            event=event,
            status__in=[Booking.Status.AMOUNT_MISMATCH, Booking.Status.NEEDS_REFUND],
        )
        .select_related("event")
        .order_by("-updated_at")[:100]
    )
    return Response({"anomalies": [_serialize_booking(b) for b in qs]})
