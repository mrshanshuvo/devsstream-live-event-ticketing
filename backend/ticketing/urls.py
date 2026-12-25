from django.urls import path
from . import views

urlpatterns = [
    path("health/", views.health),
    path("auth/register/", views.register),
    path("auth/login/", views.login),
    path("auth/me/", views.me),
    path("events/", views.list_events),
    path("events/<int:event_id>/seats/", views.event_seats),
    path("events/<int:event_id>/price-preview/", views.price_preview),
    path("holds/", views.create_hold_view),
    path("holds", views.create_hold_view),
    path("bookings/", views.my_bookings),
    path("bookings/<str:booking_id>/", views.booking_detail),
    path("bookings/<str:booking_id>/cancel/", views.cancel_seats_view),
    path("payments/fake-pay/", views.fake_gateway_pay),
    path("webhooks/payment", views.payment_webhook_view),
    path("webhooks/payment/", views.payment_webhook_view),
    path("reports/events/<int:event_id>/revenue/", views.report_revenue),
    path("reports/events/<int:event_id>/occupancy/", views.report_occupancy),
    path("reports/events/<int:event_id>/bookings/", views.report_bookings),
    path("reports/events/<int:event_id>/anomalies/", views.report_anomalies),
]
