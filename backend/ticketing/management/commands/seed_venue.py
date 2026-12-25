"""Seed Appendix A venue/event/sections/seats/promotions + demo users (+ optional Appendix B)."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from django.core.management.base import BaseCommand
from django.db import transaction

from ticketing.models import Booking, BookingSeat, Event, Payment, Promotion, Seat, Section, User, Venue
from ticketing.pricing import PromotionInput, SeatInput, price_booking

APPENDIX_A_SECTIONS = [
    ("VIP", 350000, 1, ["A", "B"], 10),
    ("GOLD", 225000, 2, ["C", "D", "E", "F"], 12),
    ("SILVER", 127500, 3, ["G", "H", "J", "K", "L", "M"], 15),  # no row I
]

APPENDIX_B = [
    ("PAY-B1", datetime(2026, 12, 30, 17, 45, 0, tzinfo=timezone.utc), ["A-1", "A-2"], ""),
    ("PAY-B2", datetime(2026, 12, 30, 18, 15, 0, tzinfo=timezone.utc), ["C-1", "C-2", "C-3", "C-4"], "STAGE15"),
    ("PAY-B3", datetime(2026, 12, 31, 17, 59, 59, tzinfo=timezone.utc), ["G-1", "G-2", "G-3"], "STAGE15"),
    ("PAY-B4", datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc), ["G-4", "G-5", "G-6"], "STAGE15"),
    ("PAY-B5", datetime(2027, 1, 9, 18, 0, 0, tzinfo=timezone.utc), ["D-5", "D-6", "D-7", "H-8"], "STAGE15"),
    ("PAY-B6", datetime(2027, 1, 10, 6, 30, 0, tzinfo=timezone.utc), [f"A-{i}" for i in range(3, 9)], ""),
]


class Command(BaseCommand):
    help = "Seed Appendix A venue, Dhaka Winter Concert, promotions, and demo users."

    def add_arguments(self, parser):
        parser.add_argument("--with-appendix-b", action="store_true", help="Also seed B1-B6 paid bookings.")

    @transaction.atomic
    def handle(self, *args, **options):
        cust_email = os.environ.get("SEED_CUSTOMER_EMAIL", "customer@example.com")
        cust_pass = os.environ.get("SEED_CUSTOMER_PASSWORD", "CustomerPass123!")
        org_email = os.environ.get("SEED_ORGANIZER_EMAIL", "organizer@example.com")
        org_pass = os.environ.get("SEED_ORGANIZER_PASSWORD", "OrganizerPass123!")

        organizer, created = User.objects.get_or_create(
            email=org_email, defaults={"role": User.Role.ORGANIZER}
        )
        if created:
            organizer.set_password(org_pass)
            organizer.save()

        customer, created = User.objects.get_or_create(
            email=cust_email, defaults={"role": User.Role.CUSTOMER}
        )
        if created:
            customer.set_password(cust_pass)
            customer.save()

        venue, _ = Venue.objects.get_or_create(name="Dhaka Concert Arena", defaults={"city": "Dhaka"})
        event, _ = Event.objects.get_or_create(
            venue=venue,
            title="Dhaka Winter Concert",
            defaults={
                "organizer": organizer,
                "starts_at": datetime(2027, 1, 15, 13, 0, 0, tzinfo=timezone.utc),  # 19:00 Asia/Dhaka
                "max_seats_per_booking": 6,
                "hold_duration_seconds": 480,
            },
        )

        for name, price_poisha, order, rows, per_row in APPENDIX_A_SECTIONS:
            sec, _ = Section.objects.get_or_create(
                venue=venue,
                name=name,
                defaults={"price_poisha": price_poisha, "sort_order": order},
            )
            seats_to_create = []
            for r in rows:
                for n in range(1, per_row + 1):
                    label = f"{r}-{n}"
                    if not Seat.objects.filter(venue=venue, label=label).exists():
                        seats_to_create.append(
                            Seat(venue=venue, section=sec, row=r, number=n, label=label)
                        )
            if seats_to_create:
                Seat.objects.bulk_create(seats_to_create)

        # Promotions live in the database (data-driven rule)
        Promotion.objects.get_or_create(
            code="P1_EARLY_BIRD",
            defaults={
                "kind": Promotion.Kind.EARLY_BIRD,
                "event": event,
                "percent_bps": 1200,
                "applies_to_sections": ["GOLD", "SILVER"],
                "valid_until": datetime(2026, 12, 31, 18, 0, 0, tzinfo=timezone.utc),
                "active": True,
            },
        )
        Promotion.objects.get_or_create(
            code="P2_GROUP",
            defaults={
                "kind": Promotion.Kind.GROUP,
                "event": event,
                "percent_bps": 800,
                "min_seats": 4,
                "active": True,
            },
        )
        Promotion.objects.get_or_create(
            code="STAGE15",
            defaults={
                "kind": Promotion.Kind.COUPON,
                "event": event,
                "percent_bps": 1500,
                "cap_poisha": 60000,
                "min_subtotal_poisha": 500000,
                "valid_until": datetime(2027, 1, 9, 18, 0, 0, tzinfo=timezone.utc),
                "active": True,
            },
        )

        if options.get("with_appendix_b"):
            promos = [
                PromotionInput(
                    p.code, p.kind, p.percent_bps, p.cap_poisha,
                    p.min_subtotal_poisha, p.min_seats,
                    tuple(p.applies_to_sections or ()), p.valid_until, p.active,
                )
                for p in Promotion.objects.filter(event=event, active=True)
            ]
            seat_map = {s.label: s for s in Seat.objects.filter(venue=venue).select_related("section")}
            for pref, at, labels, coupon in APPENDIX_B:
                if Booking.objects.filter(payment_ref=pref).exists():
                    continue
                chosen = [seat_map[l] for l in labels]
                inputs = [SeatInput(s.label, s.row, s.number, s.section.name, s.section.price_poisha) for s in chosen]
                pr = price_booking(inputs, promos, coupon, at)
                b = Booking.objects.create(
                    event=event,
                    user=customer,
                    customer_email=customer.email,
                    status=Booking.Status.PAID,
                    coupon_code=coupon,
                    payment_ref=pref,
                    gross_poisha=pr.gross_poisha,
                    early_bird_poisha=pr.early_bird_poisha,
                    subtotal_poisha=pr.subtotal_poisha,
                    discount_code=pr.discount_code,
                    discount_poisha=pr.discount_poisha,
                    service_fee_poisha=pr.service_fee_poisha,
                    vat_poisha=pr.vat_poisha,
                    payable_poisha=pr.payable_poisha,
                    held_at=at,
                    expires_at=at,
                    paid_at=at,
                )
                BookingSeat.objects.bulk_create([
                    BookingSeat(
                        booking=b, event=event, seat=s, section=s.section,
                        state=BookingSeat.SeatState.SOLD,
                        unit_gross_poisha=sb.gross_poisha,
                        early_bird_poisha=sb.early_bird_poisha,
                        net_price_poisha=sb.net_price_poisha,
                    )
                    for s, sb in zip(chosen, pr.seats)
                ])
                Payment.objects.create(
                    booking=b, payment_ref=pref, gateway_event_id=f"evt_{pref}",
                    amount_bdt=pr.payable_poisha // 100, status=Payment.Status.SUCCEEDED,
                )

        self.stdout.write(self.style.SUCCESS(f"Seeded event '{event.title}' (id={event.id})."))
