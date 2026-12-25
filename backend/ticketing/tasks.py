"""Celery background tasks: idempotent ticket generation + periodic hold expiry broadcast."""
from __future__ import annotations

from celery import shared_task

from . import clock
from .holds import _safe_broadcast, record_seat_event, release_expired_holds_for_event
from .models import Event
from .payments import generate_tickets_sync


@shared_task(bind=True, max_retries=5, default_retry_delay=5)
def generate_tickets_for_booking(self, booking_id: str) -> int:
    return generate_tickets_sync(booking_id)


@shared_task
def broadcast_expired_holds() -> dict[str, int]:
    now_dt = clock.now()
    released_total = 0
    for event in Event.objects.all():
        freed = release_expired_holds_for_event(event, now_dt)
        if freed:
            payload = record_seat_event(event, "SEATS_RELEASED", freed)
            _safe_broadcast(event.pk, payload)
            released_total += len(freed)
    return {"released": released_total}
