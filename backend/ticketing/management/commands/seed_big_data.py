"""Fast Part F generator: creates 200,000 paid bookings for a dedicated large test event."""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

from django.core.management.base import BaseCommand
from django.db import connection

from ticketing.models import Booking, Event, Section, User, Venue


class Command(BaseCommand):
    help = "Generate 200,000 paid bookings for Part F report benchmarking."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=200_000)

    def handle(self, *args, **options):
        count = options["count"]
        org_email = os.environ.get("SEED_ORGANIZER_EMAIL", "organizer@example.com")
        organizer, _ = User.objects.get_or_create(email=org_email, defaults={"role": User.Role.ORGANIZER})
        customer, _ = User.objects.get_or_create(email="customer@example.com", defaults={"role": User.Role.CUSTOMER})

        venue, _ = Venue.objects.get_or_create(name="Mega Stadium (200k Benchmark)", defaults={"city": "Dhaka"})
        event, _ = Event.objects.get_or_create(
            venue=venue,
            title="Mega Festival 2027 (Benchmark)",
            defaults={
                "organizer": organizer,
                "starts_at": datetime(2027, 2, 1, 13, 0, 0, tzinfo=timezone.utc),
            },
        )
        Section.objects.get_or_create(venue=venue, name="GA", defaults={"price_poisha": 150000, "sort_order": 1})

        existing = Booking.objects.filter(event=event).count()
        if existing >= count:
            self.stdout.write(self.style.WARNING(f"Event id={event.id} already has {existing:,} bookings."))
            return

        to_create = count - existing
        t0 = time.perf_counter()
        self.stdout.write(f"Generating {to_create:,} paid bookings for event id={event.id} via PostgreSQL COPY...")

        base_dt = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
        now_iso = datetime.now(timezone.utc).isoformat()
        with connection.cursor() as cur:
            with cur.copy(
                """
                COPY ticketing_booking (
                    id, event_id, user_id, customer_email, status, coupon_code,
                    payment_ref, idempotency_key, gross_poisha, early_bird_poisha,
                    subtotal_poisha, discount_code, discount_poisha, service_fee_poisha,
                    vat_poisha, payable_poisha, refunded_poisha, held_at, expires_at,
                    paid_at, created_at, updated_at
                ) FROM STDIN
                """
            ) as copy:
                for i in range(to_create):
                    idx = existing + i
                    held = (base_dt + timedelta(seconds=idx * 13)).isoformat()
                    pref = f"PAY-BIG-{event.id}-{idx}"
                    email = f"fan{idx % 50000}@example.com"
                    payable = 150000 + (idx % 5) * 25000
                    copy.write_row((
                        str(uuid.uuid4()), event.id, customer.id, email, "PAID", "",
                        pref, None, payable, 0, payable, "", 0, 4000, 7700, payable, 0,
                        held, held, held, now_iso, now_iso,
                    ))

        dt = time.perf_counter() - t0
        self.stdout.write(self.style.SUCCESS(f"Inserted {to_create:,} bookings in {dt:.1f}s (event id={event.id})."))
