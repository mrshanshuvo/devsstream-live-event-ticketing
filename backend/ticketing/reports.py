"""Part F high-performance SQL reports (< 300ms on 200,000 bookings).

Uses set-based SQL aggregation with Asia/Dhaka timezone conversion, `generate_series`
for zero-sale days, and keyset (cursor) pagination so page 5,000 is just as fast as page 1.
Query count is strictly constant regardless of row count (TC-22).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from django.db import connection
from django.db.models import Count, F, Q, Sum

from .clock import DHAKA_TZ
from .models import Booking, BookingSeat, Event, Section


def _dhaka_day_bounds_utc(start_day: date, end_day: date) -> tuple[datetime, datetime]:
    start_local = datetime(start_day.year, start_day.month, start_day.day, 0, 0, 0, tzinfo=DHAKA_TZ)
    end_local = datetime(end_day.year, end_day.month, end_day.day, 0, 0, 0, tzinfo=DHAKA_TZ) + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def revenue_report(event: Event, start_day: date, end_day: date) -> dict:
    """Revenue (payable) and bookings per Asia/Dhaka business day, including zero-sale days."""
    start_utc, end_utc = _dhaka_day_bounds_utc(start_day, end_day)

    with connection.cursor() as cur:
        cur.execute(
            """
            WITH days AS (
                SELECT generate_series(%s::date, %s::date, interval '1 day')::date AS day
            ),
            agg AS (
                SELECT
                    (held_at AT TIME ZONE 'Asia/Dhaka')::date AS day,
                    COUNT(*) AS bookings,
                    COALESCE(SUM(payable_poisha), 0) AS revenue_poisha,
                    COALESCE(SUM(refunded_poisha), 0) AS refunded_poisha
                FROM ticketing_booking
                WHERE event_id = %s
                  AND status IN ('PAID', 'PARTIALLY_REFUNDED', 'REFUNDED')
                  AND held_at >= %s
                  AND held_at < %s
                GROUP BY 1
            )
            SELECT
                d.day::text,
                COALESCE(a.bookings, 0),
                COALESCE(a.revenue_poisha, 0),
                COALESCE(a.refunded_poisha, 0)
            FROM days d
            LEFT JOIN agg a ON a.day = d.day
            ORDER BY d.day ASC
            """,
            [start_day, end_day, event.pk, start_utc, end_utc],
        )
        rows = [
            {
                "date": r[0],
                "bookings": int(r[1]),
                "revenue_poisha": int(r[2]),
                "refunded_poisha": int(r[3]),
            }
            for r in cur.fetchall()
        ]

    # Single aggregate query for totals
    total_bookings = sum(r["bookings"] for r in rows)
    total_revenue = sum(r["revenue_poisha"] for r in rows)
    total_refunds = sum(r["refunded_poisha"] for r in rows)

    return {
        "event_id": event.pk,
        "timezone": "Asia/Dhaka",
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "total_bookings": total_bookings,
        "total_revenue_poisha": total_revenue,
        "total_refunds_poisha": total_refunds,
        "days": rows,
    }


def occupancy_report(event: Event) -> dict:
    """Seats sold, capacity, occupancy %, and refunds paid per section (constant 2 queries)."""
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT
                sec.id,
                sec.name,
                sec.price_poisha,
                COUNT(DISTINCT s.id) AS capacity,
                COALESCE(bs.sold_count, 0) AS sold_count,
                COALESCE(bs.refund_poisha, 0) AS refund_poisha
            FROM ticketing_section sec
            JOIN ticketing_seat s ON s.section_id = sec.id
            LEFT JOIN (
                SELECT
                    section_id,
                    COUNT(*) FILTER (WHERE state = 'SOLD') AS sold_count,
                    COALESCE(SUM(refund_poisha), 0) AS refund_poisha
                FROM ticketing_bookingseat
                WHERE event_id = %s
                GROUP BY section_id
            ) bs ON bs.section_id = sec.id
            WHERE sec.venue_id = %s
            GROUP BY sec.id, sec.name, sec.price_poisha, sec.sort_order, bs.sold_count, bs.refund_poisha
            ORDER BY sec.sort_order, sec.name
            """,
            [event.pk, event.venue_id],
        )
        sections = []
        for sec_id, name, price, cap, sold, refund in cur.fetchall():
            occ = round((sold * 100.0 / cap), 2) if cap else 0.0
            sections.append({
                "section_id": sec_id,
                "section": name,
                "price_poisha": int(price),
                "capacity": int(cap),
                "seats_sold": int(sold),
                "occupancy_pct": occ,
                "refunds_paid_poisha": int(refund),
            })

    return {"event_id": event.pk, "sections": sections}


def bookings_list_report(
    event: Event,
    *,
    email: str = "",
    status: str = "",
    limit: int = 25,
    cursor_held_at: str = "",
    cursor_id: str = "",
) -> dict:
    """Fast keyset-paginated booking list (constant SQL query count for 10 or 100 rows)."""
    limit = max(1, min(100, int(limit)))
    qs = Booking.objects.filter(event=event).order_by("-held_at", "-id")
    if email:
        qs = qs.filter(customer_email__istartswith=email.strip().lower())
    if status:
        qs = qs.filter(status=status.strip().upper())

    if cursor_held_at and cursor_id:
        c_dt = datetime.fromisoformat(cursor_held_at.replace("Z", "+00:00"))
        qs = qs.filter(Q(held_at__lt=c_dt) | (Q(held_at=c_dt) & Q(id__lt=cursor_id)))

    items = list(
        qs.values(
            "id",
            "payment_ref",
            "customer_email",
            "status",
            "payable_poisha",
            "refunded_poisha",
            "discount_code",
            "held_at",
            "paid_at",
        )[: limit + 1]
    )
    has_next = len(items) > limit
    items = items[:limit]

    next_cursor = None
    if has_next and items:
        last = items[-1]
        next_cursor = {
            "held_at": last["held_at"].isoformat(),
            "id": str(last["id"]),
        }

    # Single constant-count query for seat labels across the returned page
    seat_map: dict[str, list[str]] = {}
    if items:
        ids = [it["id"] for it in items]
        for bid, label in (
            BookingSeat.objects.filter(booking_id__in=ids)
            .select_related("seat")
            .order_by("seat__row", "seat__number")
            .values_list("booking_id", "seat__label")
        ):
            seat_map.setdefault(str(bid), []).append(label)

    results = [
        {
            "id": str(it["id"]),
            "payment_ref": it["payment_ref"],
            "customer_email": it["customer_email"],
            "status": it["status"],
            "payable_poisha": it["payable_poisha"],
            "refunded_poisha": it["refunded_poisha"],
            "discount_code": it["discount_code"],
            "held_at": it["held_at"].isoformat(),
            "paid_at": it["paid_at"].isoformat() if it["paid_at"] else None,
            "seats": seat_map.get(str(it["id"]), []),
        }
        for it in items
    ]
    return {"results": results, "has_next": has_next, "next_cursor": next_cursor}
