import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ticketing.models import Event
from ticketing.reports import bookings_list_report


@pytest.mark.django_db
def test_tc22_constant_query_count():
    call_command("seed_venue", "--with-appendix-b")
    event = Event.objects.get(title="Dhaka Winter Concert")
    with CaptureQueriesContext(connection) as q10:
        bookings_list_report(event, limit=10)
    with CaptureQueriesContext(connection) as q100:
        bookings_list_report(event, limit=100)
    assert len(q10) == len(q100)
