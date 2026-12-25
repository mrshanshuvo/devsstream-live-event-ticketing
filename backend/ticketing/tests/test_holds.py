from datetime import datetime, timedelta, timezone

import pytest
from django.core.management import call_command

from ticketing import clock
from ticketing.holds import HoldError, create_hold
from ticketing.models import Booking, BookingSeat, Event, Seat, User


@pytest.fixture
def seeded_event(db):
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    customer = User.objects.get(email="customer@example.com")
    return event, customer


def _mark_sold(event: Event, user: User, labels: list[str], pref: str):
    b = Booking.objects.create(
        event=event, user=user, customer_email=user.email, status=Booking.Status.PAID,
        payment_ref=pref, held_at=clock.now(), expires_at=clock.now(), paid_at=clock.now(),
    )
    seats = Seat.objects.filter(venue=event.venue, label__in=labels)
    BookingSeat.objects.bulk_create([
        BookingSeat(booking=b, event=event, seat=s, section=s.section, state=BookingSeat.SeatState.SOLD)
        for s in seats
    ])


@pytest.mark.django_db
def test_tc01_max_6_seats(seeded_event):
    event, user = seeded_event
    with pytest.raises(HoldError) as exc:
        create_hold(event=event, user=user, seat_labels=[f"G-{i}" for i in range(1, 8)])
    assert exc.value.status_code == 400
    assert any(v["rule"] == "MAX_SEATS" for v in exc.value.violations)


@pytest.mark.django_db
def test_tc02_lonely_seat_blocked_then_allowed(seeded_event):
    event, user = seeded_event
    _mark_sold(event, user, ["C-1", "C-2", "C-3", "C-4"], "PAY-TC02")
    with pytest.raises(HoldError) as exc:
        create_hold(event=event, user=user, seat_labels=["C-6", "C-7"])
    assert any(v["rule"] == "LONELY_SEAT" and "C-5" in v["seats"] for v in exc.value.violations)
    res = create_hold(event=event, user=user, seat_labels=["C-5", "C-6"])
    assert res.seat_labels == ["C-5", "C-6"]


@pytest.mark.django_db
def test_tc03_multiple_lonely_seats_listed(seeded_event):
    event, user = seeded_event
    with pytest.raises(HoldError) as exc:
        create_hold(event=event, user=user, seat_labels=["D-2", "D-3", "D-5"])
    lonely = [s for v in exc.value.violations if v["rule"] == "LONELY_SEAT" for s in v["seats"]]
    assert "D-1" in lonely and "D-4" in lonely


@pytest.mark.django_db
def test_tc04_already_lonely_seat_allowed(seeded_event):
    event, user = seeded_event
    _mark_sold(event, user, ["F-1", "F-3"], "PAY-TC04")
    res = create_hold(event=event, user=user, seat_labels=["F-2"])
    assert res.seat_labels == ["F-2"]


@pytest.mark.django_db
def test_tc14_expired_hold_free_immediately(seeded_event):
    event, user = seeded_event
    user2 = User.objects.create_user(email="u2@example.com", password="Password123!")
    t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
    with clock.override_clock(t0):
        create_hold(event=event, user=user, seat_labels=["C-1", "C-2"])
    with clock.override_clock(t0 + timedelta(minutes=8, seconds=1)):
        res = create_hold(event=event, user=user2, seat_labels=["C-1", "C-2"])
        assert res.seat_labels == ["C-1", "C-2"]


@pytest.mark.django_db
def test_tc15_idempotency_key_returns_same_hold(seeded_event):
    event, user = seeded_event
    r1 = create_hold(event=event, user=user, seat_labels=["A-1", "A-2"], idempotency_key="same-key-1")
    r2 = create_hold(event=event, user=user, seat_labels=["A-1", "A-2"], idempotency_key="same-key-1")
    assert r1.booking.id == r2.booking.id
    assert r2.reused is True
