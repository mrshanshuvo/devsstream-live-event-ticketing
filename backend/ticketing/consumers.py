"""WebSocket consumer for live seat map updates (Part D & D6 catch-up)."""
from __future__ import annotations

import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer


@database_sync_to_async
def _event_exists(event_id: int) -> bool:
    from .models import Event
    return Event.objects.filter(pk=event_id).exists()


@database_sync_to_async
def _events_since(event_id: int, last_seq: int) -> list[dict]:
    from .models import SeatEventLog
    return list(
        SeatEventLog.objects.filter(event_id=event_id, seq__gt=last_seq)
        .order_by("seq")
        .values_list("payload", flat=True)[:500]
    )


class SeatMapConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.event_id = int(self.scope["url_route"]["kwargs"]["event_id"])
        # Public seat availability map requires an existing event; organizer-only streams
        # remain protected via REST RBAC and user-scoped bookings.
        if not await _event_exists(self.event_id):
            await self.close(code=4404)
            return
        self.group_name = f"event_{self.event_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        """Support D6 catch-up: client sends {"type": "sync", "last_seq": N} after reconnect."""
        if not text_data:
            return
        try:
            msg = json.loads(text_data)
        except Exception:
            return
        if msg.get("type") == "sync":
            last_seq = int(msg.get("last_seq", 0))
            missed = await _events_since(self.event_id, last_seq)
            await self.send(text_data=json.dumps({"type": "catchup", "events": missed}))

    async def seat_update(self, event):
        await self.send(text_data=json.dumps(event["payload"]))
