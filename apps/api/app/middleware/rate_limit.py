from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import get_settings


def _get_user_id_or_ip(request) -> str:
    """Rate-limit key: authenticated user ID if present, else remote IP."""
    user = getattr(request.state, "user", None)
    if user is not None:
        return str(user.id)
    return get_remote_address(request)


limiter = Limiter(key_func=_get_user_id_or_ip, default_limits=[get_settings().rate_limit_default])
# PUT /v1/auth/me/avatar decodes an image every time (tracker row 52): plenty for a person,
# a bound for a script. Keyed like `limiter` (the account, else the address).
AVATAR_UPLOAD_LIMIT = "20/hour"
# Comments per person, over all entries together (row 122): use it with `shared_limit`,
# because `limit` counts every entry's URL on its own.
COMMENT_LIMIT = "10/minute"
# Turning phone notices on: a person does it once per phone.
PUSH_SUBSCRIBE_LIMIT = "20/hour"
auth_limiter = Limiter(key_func=get_remote_address, default_limits=[get_settings().rate_limit_auth])

# Link-only public API: always keyed by IP (callers are anonymous). key_style="endpoint"
# counts per route (view function), not per URL: with slowapi's default "url" every item's
# claim URL had its own counter, and the URL (with the link token) was the scope slowapi
# logs when a limit is hit. Claim and undo stay separate counters (separate routes).
public_limiter = Limiter(key_func=get_remote_address, key_style="endpoint")
PUBLIC_READ_LIMIT = "60/minute"
PUBLIC_WRITE_LIMIT = "20/hour"
# Guest photo uploads (up to 50 MB each) and creating the sender they upload as: per IP,
# counted apart from the other writes. 200 an hour because a party shares one Wi-Fi or
# mobile IP (Andrew, 2026-12-01). The "server busy" 503 never counts: see
# public.upload_slot.
PUBLIC_UPLOAD_LIMIT = "200/hour"
