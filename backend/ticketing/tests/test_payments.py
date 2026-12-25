import json
from datetime import timedelta

import pytest
from django.core.management import call_command

from ticketing import clock
from ticketing.holds import create_hold
from ticketing.models import Booking, Event, User, WebhookEvent
from ticketing.payments import compute_webhook_signature, process_payment_webhook

SECRET = "whsec_fullstack_test"


def test_appendix_c_example_1_signature():
    body = b'{"event_id":"evt_1001","type":"payment.succeeded","payment_ref":"PAY-1001","amount":7220}'
    assert compute_webhook_signature(SECRET, 1798700000, body) == "80b3d49b457bfe360e0575fcdb493bc3e406db312494266eddb9018c71d6d7d4"


@pytest.mark.django_db
def test_tc17_late_failed_keeps_paid():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    user = User.objects.get(email="customer@example.com")
    b = create_hold(event=event, user=user, seat_labels=["A-1", "A-2"]).booking
    ts = str(int(clock.now().timestamp()))
    ok_raw = json.dumps({"event_id": "evt_ok", "type": "payment.succeeded", "payment_ref": b.payment_ref, "amount": b.payable_poisha // 100}, separators=(",", ":")).encode()
    fail_raw = json.dumps({"event_id": "evt_fail", "type": "payment.failed", "payment_ref": b.payment_ref, "amount": b.payable_poisha // 100}, separators=(",", ":")).encode()
    process_payment_webhook(raw_body=ok_raw, timestamp_header=ts, signature_header=compute_webhook_signature(SECRET, ts, ok_raw), secret=SECRET)
    process_payment_webhook(raw_body=fail_raw, timestamp_header=ts, signature_header=compute_webhook_signature(SECRET, ts, fail_raw), secret=SECRET)
    b.refresh_from_db()
    assert b.status == Booking.Status.PAID


@pytest.mark.django_db
def test_tc18_late_payment_after_resold_marks_needs_refund():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    u1 = User.objects.get(email="customer@example.com")
    u2 = User.objects.create_user(email="buyer2@example.com", password="Password123!")
    t0 = clock.now()
    with clock.override_clock(t0):
        b1 = create_hold(event=event, user=u1, seat_labels=["C-1", "C-2"]).booking
    with clock.override_clock(t0 + timedelta(minutes=9)):
        b2 = create_hold(event=event, user=u2, seat_labels=["C-1", "C-2"]).booking
        ts = str(int(clock.now().timestamp()))
        r2 = json.dumps({"event_id": "evt_b2", "type": "payment.succeeded", "payment_ref": b2.payment_ref, "amount": b2.payable_poisha // 100}, separators=(",", ":")).encode()
        process_payment_webhook(raw_body=r2, timestamp_header=ts, signature_header=compute_webhook_signature(SECRET, ts, r2), secret=SECRET)
        r1 = json.dumps({"event_id": "evt_b1", "type": "payment.succeeded", "payment_ref": b1.payment_ref, "amount": b1.payable_poisha // 100}, separators=(",", ":")).encode()
        process_payment_webhook(raw_body=r1, timestamp_header=ts, signature_header=compute_webhook_signature(SECRET, ts, r1), secret=SECRET)
    b1.refresh_from_db()
    b2.refresh_from_db()
    assert b2.status == Booking.Status.PAID
    assert b1.status == Booking.Status.NEEDS_REFUND


@pytest.mark.django_db
def test_tc19_tampered_body_or_old_timestamp_rejected():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    u1 = User.objects.get(email="customer@example.com")
    b = create_hold(event=event, user=u1, seat_labels=["A-1", "A-2"]).booking
    raw = json.dumps({"event_id": "evt_t19", "type": "payment.succeeded", "payment_ref": b.payment_ref, "amount": b.payable_poisha // 100}, separators=(",", ":")).encode()
    ts_now = str(int(clock.now().timestamp()))
    sig = compute_webhook_signature(SECRET, ts_now, raw)
    tampered = raw.replace(b"succeeded", b"succeedeX")
    out1 = process_payment_webhook(raw_body=tampered, timestamp_header=ts_now, signature_header=sig, secret=SECRET)
    assert out1.http_status == 400
    ts_old = str(int(clock.now().timestamp()) - 360)
    out2 = process_payment_webhook(raw_body=raw, timestamp_header=ts_old, signature_header=compute_webhook_signature(SECRET, ts_old, raw), secret=SECRET)
    assert out2.http_status == 400
    b.refresh_from_db()
    assert b.status == Booking.Status.HELD
    assert WebhookEvent.objects.count() >= 2
