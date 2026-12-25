import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from ticketing.holds import create_hold
from ticketing.models import Event, User


@pytest.mark.django_db
def test_tc20_rbac_customer_cannot_view_other_booking_or_reports():
    call_command("seed_venue")
    event = Event.objects.get(title="Dhaka Winter Concert")
    u_a = User.objects.get(email="customer@example.com")
    u_b = User.objects.create_user(email="other@example.com", password="Password123!")
    booking_a = create_hold(event=event, user=u_a, seat_labels=["A-1", "A-2"]).booking

    client = APIClient()
    client.force_authenticate(user=u_b)
    r_other = client.get(f"/bookings/{booking_a.id}/")
    assert r_other.status_code == 404
    r_report = client.get(f"/reports/events/{event.id}/revenue/")
    assert r_report.status_code == 403
