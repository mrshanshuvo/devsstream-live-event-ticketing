"""Real PostgreSQL concurrency tests: TC-05, TC-06, TC-07, TC-16."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.management import call_command
from django.db import close_old_connections, connection

from ticketing import clock
from ticketing.holds import HoldError, create_hold
from ticketing.models import BookingSeat, Event, Ticket, User
from ticketing.payments import compute_webhook_signature, process_payment_webhook


@pytest.mark.django_db(transaction=True)
def test_tc05_50_parallel_holds_for_same_seats():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    users = [
        User.objects.create_user(email=f"race{i}@example.com", password="Password123!")
        for i in range(50)
    ]

    barrier = threading.Barrier(50)
    def worker(u):
        close_old_connections()
        try:
            barrier.wait(timeout=15)
            create_hold(event=event, user=u, seat_labels=["C-1", "C-2"])
            return ("OK", [])
        except HoldError as e:
            return (str(e.status_code), e.taken_seats)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(worker, users))

    oks = [r for r in results if r[0] == "OK"]
    conflicts = [r for r in results if r[0] == "409"]
    assert len(oks) == 1
    assert len(conflicts) == 49
    for _, taken in conflicts:
        assert "C-1" in taken and "C-2" in taken


@pytest.mark.django_db(transaction=True)
def test_tc06_parallel_e1_e2_vs_e4_e5_never_leaves_e3_lonely():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    u1 = User.objects.create_user(email="e1@example.com", password="Password123!")
    u2 = User.objects.create_user(email="e2@example.com", password="Password123!")

    for _ in range(20):
        BookingSeat.objects.filter(event=event).delete()
        barrier = threading.Barrier(2)
        def worker(args):
            u, labels = args
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                create_hold(event=event, user=u, seat_labels=labels)
                return "OK"
            except HoldError:
                return "BLOCKED"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as ex:
            res = list(ex.map(worker, [(u1, ["E-1", "E-2"]), (u2, ["E-4", "E-5"])]))
        assert res.count("OK") == 1
        assert res.count("BLOCKED") == 1


@pytest.mark.django_db(transaction=True)
def test_tc07_reversed_order_no_deadlock():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    u1 = User.objects.create_user(email="d1@example.com", password="Password123!")
    u2 = User.objects.create_user(email="d2@example.com", password="Password123!")

    for _ in range(20):
        BookingSeat.objects.filter(event=event).delete()
        barrier = threading.Barrier(2)
        def worker(args):
            u, labels = args
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                create_hold(event=event, user=u, seat_labels=labels)
                return "OK"
            except HoldError:
                return "BLOCKED"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as ex:
            res = list(ex.map(worker, [(u1, ["C-1", "C-2", "C-3"]), (u2, ["C-3", "C-2", "C-1"])]))
        assert res.count("OK") == 1
        assert res.count("BLOCKED") == 1


@pytest.mark.django_db(transaction=True)
def test_tc16_duplicate_webhook_3x_parallel():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    user = User.objects.get(email="customer@example.com")
    hold = create_hold(event=event, user=user, seat_labels=["A-1", "A-2"])
    b = hold.booking
    raw = json.dumps({
        "event_id": "evt_parallel_16",
        "type": "payment.succeeded",
        "payment_ref": b.payment_ref,
        "amount": b.payable_poisha // 100,
    }, separators=(",", ":")).encode("utf-8")
    ts = str(int(clock.now().timestamp()))
    sig = compute_webhook_signature("whsec_fullstack_test", ts, raw)

    barrier = threading.Barrier(3)
    def send_once(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return process_payment_webhook(raw_body=raw, timestamp_header=ts, signature_header=sig, secret="whsec_fullstack_test")
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=3) as ex:
        outs = list(ex.map(send_once, range(3)))

    assert all(o.http_status == 200 for o in outs)
    b.refresh_from_db()
    assert b.status == "PAID"
    assert Ticket.objects.filter(booking=b).count() == 2
