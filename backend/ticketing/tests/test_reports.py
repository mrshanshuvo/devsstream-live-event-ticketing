import uuid
from datetime import datetime, timedelta, timezone

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ticketing import clock
from ticketing.holds import HoldError, create_hold
from ticketing.models import Booking, Event, Promotion, Seat, Section, User, Venue
from ticketing.reports import bookings_list_report


@pytest.mark.django_db
def test_tc22_constant_query_count():
    call_command("seed_venue", "--with-appendix-b")
    event = Event.objects.get(title="Dhaka Winter Concert")
    user = User.objects.get(email="customer@example.com")
    base_dt = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    Booking.objects.bulk_create([
        Booking(
            event=event,
            user=user,
            customer_email=f"fan{i}@example.com",
            status=Booking.Status.PAID,
            payment_ref=f"PAY-QCNT-{i}",
            gross_poisha=200000,
            subtotal_poisha=200000,
            payable_poisha=200000,
            held_at=base_dt + timedelta(minutes=i),
            expires_at=base_dt + timedelta(minutes=i + 8),
            paid_at=base_dt + timedelta(minutes=i),
        )
        for i in range(120)
    ])
    with CaptureQueriesContext(connection) as q10:
        r10 = bookings_list_report(event, limit=10)
    with CaptureQueriesContext(connection) as q100:
        r100 = bookings_list_report(event, limit=100)
    assert len(r10["results"]) == 10
    assert len(r100["results"]) == 100
    assert len(q10) == len(q100)


@pytest.mark.django_db
def test_different_venue_without_code_changes():
    org = User.objects.create_user(email="org2@example.com", password="Password123!", role=User.Role.ORGANIZER)
    cust = User.objects.create_user(email="cust2@example.com", password="Password123!", role=User.Role.CUSTOMER)
    venue = Venue.objects.create(name="Chittagong Dome", city="Chattogram")
    event = Event.objects.create(
        venue=venue,
        organizer=org,
        title="CTG Rock Night",
        starts_at=datetime(2027, 3, 1, 13, 0, 0, tzinfo=timezone.utc),
        max_seats_per_booking=4,
        hold_duration_seconds=300,
    )
    plat = Section.objects.create(venue=venue, name="PLATINUM", price_poisha=500000, sort_order=1)
    balc = Section.objects.create(venue=venue, name="BALCONY", price_poisha=90000, sort_order=2)
    Seat.objects.bulk_create([
        Seat(venue=venue, section=plat, row="P", number=n, label=f"P-{n}") for n in range(1, 7)
    ] + [
        Seat(venue=venue, section=balc, row="Q", number=n, label=f"Q-{n}") for n in range(1, 7)
    ])
    Promotion.objects.create(
        code="FEST20",
        kind=Promotion.Kind.COUPON,
        event=event,
        percent_bps=2000,
        cap_poisha=200000,
        min_subtotal_poisha=100000,
        valid_until=datetime(2027, 2, 28, 18, 0, 0, tzinfo=timezone.utc),
        active=True,
    )
    with clock.override_clock(datetime(2027, 2, 1, 10, 0, 0, tzinfo=timezone.utc)):
        hold = create_hold(event=event, user=cust, seat_labels=["P-1", "P-2"], coupon_code="FEST20")
        assert hold.booking.gross_poisha == 1_000_000
        assert hold.booking.discount_code == "FEST20"
        assert hold.booking.discount_poisha == 200_000
        assert hold.booking.payable_poisha > 0
        with pytest.raises(HoldError) as exc:
            create_hold(event=event, user=cust, seat_labels=["Q-1", "Q-2", "Q-3", "Q-4", "Q-5"])
        assert exc.value.status_code == 400
        assert any(v["rule"] == "MAX_SEATS" for v in exc.value.violations)
