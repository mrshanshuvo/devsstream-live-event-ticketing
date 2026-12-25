"""JWT authentication middleware for Django Channels WebSockets (Part E)."""
from __future__ import annotations

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.tokens import AccessToken


@database_sync_to_async
def _get_user(token_str: str):
    from .models import User
    try:
        token = AccessToken(token_str)
        return User.objects.get(pk=token["user_id"])
    except Exception:
        return AnonymousUser()


class JWTAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        query = parse_qs(scope.get("query_string", b"").decode("utf-8"))
        token_list = query.get("token") or []
        token_str = token_list[0] if token_list else ""
        if not token_str:
            headers = dict(scope.get("headers") or [])
            auth_hdr = headers.get(b"authorization", b"").decode("utf-8")
            if auth_hdr.lower().startswith("bearer "):
                token_str = auth_hdr[7:].strip()
        scope["user"] = await _get_user(token_str) if token_str else AnonymousUser()
        return await super().__call__(scope, receive, send)
