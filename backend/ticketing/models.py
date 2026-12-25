"""Database schema for Live Event Ticketing Platform.

All money is stored as integer poisha (1 BDT = 100 poisha).
All limits, sections, rows, prices, and promotions live in the database.
"""
from __future__ import annotations

import uuid
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models import Q


class UserManager(BaseUserManager):
    def create_user(self, email: str, password: str | None = None, **extra):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("role", User.Role.ORGANIZER)
        return self.create_user(email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "customer", "Customer"
        ORGANIZER = "organizer", "Organizer"

    username = None  # type: ignore[assignment]
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.CUSTOMER)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []
    objects = UserManager()

    def __str__(self) -> str:
        return f"{self.email} ({self.role})"


class Venue(models.Model):
    name = models.CharField(max_length=200)
    city = models.CharField(max_length=100, default="Dhaka")

    def __str__(self) -> str:
        return self.name


class Event(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="events")
    organizer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="organized_events")
    title = models.CharField(max_length=255)
    starts_at = models.DateTimeField()
    max_seats_per_booking = models.PositiveIntegerField(default=6)
    hold_duration_seconds = models.PositiveIntegerField(default=480)  # 8 minutes
    version = models.BigIntegerField(default=0)  # Monotonic WS sequence for D6 catch-up
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.title


class Section(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="sections")
    name = models.CharField(max_length=100)
    price_poisha = models.BigIntegerField()  # 1 BDT = 100 poisha
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = (("venue", "name"),)
        ordering = ["sort_order", "name"]
        constraints = [
            models.CheckConstraint(condition=Q(price_poisha__gte=0), name="section_price_nonneg"),
        ]

    def __str__(self) -> str:
        return f"{self.venue.name} - {self.name}"


class Seat(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="seats")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="seats")
    row = models.CharField(max_length=8)
    number = models.PositiveIntegerField()
    label = models.CharField(max_length=16)  # e.g. "C-7"

    class Meta:
        unique_together = (("venue", "label"), ("venue", "row", "number"))
        ordering = ["row", "number"]
        indexes = [
            models.Index(fields=["venue", "row", "number"], name="idx_seat_venue_row_num"),
        ]

    def __str__(self) -> str:
        return self.label


class Promotion(models.Model):
    class Kind(models.TextChoices):
        EARLY_BIRD = "EARLY_BIRD", "Early Bird (per seat)"
        GROUP = "GROUP", "Group Discount"
        COUPON = "COUPON", "Coupon Code"

    code = models.CharField(max_length=32, unique=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="promotions", null=True, blank=True)
    percent_bps = models.PositiveIntegerField()  # e.g. 1200 = 12.00%
    cap_poisha = models.BigIntegerField(null=True, blank=True)
    min_subtotal_poisha = models.BigIntegerField(null=True, blank=True)
    min_seats = models.PositiveIntegerField(null=True, blank=True)
    applies_to_sections = models.JSONField(default=list, blank=True)  # list of section names or []
    valid_until = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return f"{self.code} ({self.kind})"


class Booking(models.Model):
    class Status(models.TextChoices):
        HELD = "HELD", "Held"
        PAID = "PAID", "Paid"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"
        PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "Partially Refunded"
        REFUNDED = "REFUNDED", "Refunded"
        NEEDS_REFUND = "NEEDS_REFUND", "Needs Refund"
        AMOUNT_MISMATCH = "AMOUNT_MISMATCH", "Amount Mismatch"
        PAYMENT_FAILED = "PAYMENT_FAILED", "Payment Failed"

    # Explicit state machine (D4)
    ALLOWED_TRANSITIONS: dict[str, set[str]] = {
        Status.HELD: {
            Status.PAID,
            Status.EXPIRED,
            Status.PAYMENT_FAILED,
            Status.AMOUNT_MISMATCH,
            Status.NEEDS_REFUND,
            Status.CANCELLED,
        },
        Status.PAYMENT_FAILED: {Status.PAID, Status.EXPIRED, Status.NEEDS_REFUND, Status.AMOUNT_MISMATCH},
        Status.EXPIRED: {Status.PAID, Status.NEEDS_REFUND, Status.AMOUNT_MISMATCH},
        Status.PAID: {Status.PARTIALLY_REFUNDED, Status.REFUNDED},
        Status.PARTIALLY_REFUNDED: {Status.PARTIALLY_REFUNDED, Status.REFUNDED},
        Status.REFUNDED: set(),
        Status.CANCELLED: set(),
        Status.NEEDS_REFUND: {Status.REFUNDED},
        Status.AMOUNT_MISMATCH: {Status.PAID, Status.NEEDS_REFUND, Status.REFUNDED},
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="bookings")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="bookings")
    customer_email = models.EmailField()  # Denormalized for fast indexed report search
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.HELD)
    coupon_code = models.CharField(max_length=32, blank=True, default="")
    payment_ref = models.CharField(max_length=64, unique=True)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)

    # Exact integer poisha pricing snapshot locked at hold creation time
    gross_poisha = models.BigIntegerField(default=0)
    early_bird_poisha = models.BigIntegerField(default=0)
    subtotal_poisha = models.BigIntegerField(default=0)
    discount_code = models.CharField(max_length=32, blank=True, default="")
    discount_poisha = models.BigIntegerField(default=0)
    service_fee_poisha = models.BigIntegerField(default=0)
    vat_poisha = models.BigIntegerField(default=0)
    payable_poisha = models.BigIntegerField(default=0)  # Rounded to whole BDT (multiple of 100)
    refunded_poisha = models.BigIntegerField(default=0)

    held_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    tickets_generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["event", "status", "held_at"], name="idx_booking_evt_st_held"),
            models.Index(fields=["event", "held_at", "id"], name="idx_booking_evt_held_id"),
            models.Index(fields=["event", "customer_email"], name="idx_booking_evt_email"),
            models.Index(fields=["user", "-created_at"], name="idx_booking_user_created"),
            models.Index(fields=["status", "expires_at"], name="idx_booking_status_exp"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "event", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="uniq_booking_user_event_idem",
            ),
            models.CheckConstraint(condition=Q(payable_poisha__gte=0), name="booking_payable_nonneg"),
            models.CheckConstraint(condition=Q(refunded_poisha__gte=0), name="booking_refunded_nonneg"),
        ]

    def can_transition_to(self, new_status: str) -> bool:
        if new_status == self.status:
            return True
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def __str__(self) -> str:
        return f"{self.payment_ref} ({self.status})"


class BookingSeat(models.Model):
    class SeatState(models.TextChoices):
        HELD = "HELD", "Held"
        SOLD = "SOLD", "Sold"
        RELEASED = "RELEASED", "Released"
        CANCELLED = "CANCELLED", "Cancelled"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="booking_seats")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="booking_seats")
    seat = models.ForeignKey(Seat, on_delete=models.CASCADE, related_name="booking_seats")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="booking_seats")
    state = models.CharField(max_length=16, choices=SeatState.choices, default=SeatState.HELD)
    unit_gross_poisha = models.BigIntegerField(default=0)
    early_bird_poisha = models.BigIntegerField(default=0)
    net_price_poisha = models.BigIntegerField(default=0)
    refund_poisha = models.BigIntegerField(default=0)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = (("booking", "seat"),)
        constraints = [
            # Database-level guarantee: a seat can never be SOLD twice for the same event.
            models.UniqueConstraint(
                fields=["event", "seat"],
                condition=Q(state="SOLD"),
                name="uniq_sold_event_seat",
            ),
            # A seat can never have two active HELD rows for the same event.
            models.UniqueConstraint(
                fields=["event", "seat"],
                condition=Q(state="HELD"),
                name="uniq_held_event_seat",
            ),
        ]
        indexes = [
            models.Index(fields=["event", "state", "seat"], name="idx_bseat_evt_state_seat"),
            models.Index(fields=["event", "section", "state"], name="idx_bseat_evt_sec_state"),
        ]


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"
        NEEDS_REFUND = "NEEDS_REFUND", "Needs Refund"
        AMOUNT_MISMATCH = "AMOUNT_MISMATCH", "Amount Mismatch"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="payments")
    payment_ref = models.CharField(max_length=64, db_index=True)
    gateway_event_id = models.CharField(max_length=128, unique=True, null=True, blank=True)
    amount_bdt = models.BigIntegerField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING)
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class WebhookEvent(models.Model):
    """Append-only audit log of every received payment webhook event. Nothing is deleted."""

    event_id = models.CharField(max_length=128, db_index=True)
    event_type = models.CharField(max_length=64)
    payment_ref = models.CharField(max_length=64, db_index=True)
    amount_bdt = models.BigIntegerField(null=True, blank=True)
    timestamp_header = models.CharField(max_length=64)
    signature_header = models.CharField(max_length=128)
    raw_body = models.TextField()
    signature_valid = models.BooleanField(default=False)
    processed = models.BooleanField(default=False)
    outcome = models.CharField(max_length=64, blank=True, default="")
    received_at = models.DateTimeField()

    class Meta:
        indexes = [
            models.Index(fields=["event_id", "processed"], name="idx_webhook_evtid_proc"),
        ]


class Ticket(models.Model):
    """Issued once per paid booking seat. Safe to run ticket generation twice."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="tickets")
    booking_seat = models.OneToOneField(BookingSeat, on_delete=models.CASCADE, related_name="ticket")
    seat_label = models.CharField(max_length=16)
    code = models.CharField(max_length=64, unique=True)
    issued_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.code} ({self.seat_label})"


class SeatEventLog(models.Model):
    """Monotonic event log for WebSocket D6 catch-up when a browser misses messages."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="seat_event_logs")
    seq = models.BigIntegerField()
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (("event", "seq"),)
        indexes = [
            models.Index(fields=["event", "seq"], name="idx_seatlog_evt_seq"),
        ]
