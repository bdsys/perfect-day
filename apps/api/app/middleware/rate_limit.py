from __future__ import annotations

import math
import time

from fastapi import Request, Response
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import _find_route_handler, _should_exempt, sync_check_limits
from slowapi.util import get_remote_address
from starlette.types import ASGIApp, Receive, Scope, Send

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
# POST /v1/photos stores up to 50 MB a time: a bound for a script that a big batch of phone
# photos never meets. The web queue sends 3 at a time and the server decodes 2 at a time
# (services/photos.py DECODE_SLOTS), so passing 100 a minute for ten minutes in a row takes
# more than a home connection and the NUC can do. It is the general limit's rate, counted
# per account and over ten minutes, so a quick start is no longer cut off after 100.
# Whoever does meet it waits at most ten minutes (Retry-After).
PHOTO_UPLOAD_LIMIT = "1000/10 minutes"
# GET /v1/photos/{id}/copy reads and decodes a full-size photo on every save, over all photos
# together (use `shared_limit`: `limit` counts every photo's URL on its own). One tap saves
# one photo, so one every two seconds for ten minutes is more than a person does.
PHOTO_COPY_LIMIT = "300/10 minutes"
# POST /v1/photos/download: up to 200 originals each time, one download at a time.
PHOTO_DOWNLOAD_LIMIT = "20/10 minutes"
# POST /v1/export/ticket: one for each file, and a large diary is many files.
EXPORT_LIMIT = "60/10 minutes"
# POST /v1/export/sign-in-again: per account, so a signed-in device is no place to guess.
SIGN_IN_AGAIN_LIMIT = "10/10 minutes"
# Regenerate, over all entries together (use `shared_limit`): each one is a paid AI call, and
# Plus and Family have no monthly cap. One a minute for a whole hour: nobody reads drafts
# faster than that.
REGENERATE_LIMIT = "60/hour"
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


def rate_limited(request: Request, exc: RateLimitExceeded) -> Response:
    """slowapi's 429, plus how many seconds until the limit that was hit starts over."""
    response = _rate_limit_exceeded_handler(request, exc)
    hit = getattr(request.state, "view_rate_limit", None)
    if hit is not None:
        item, args = hit
        # Each limiter counts in its own memory; one that never saw this key answers "now".
        resets_at = max(
            each.limiter.get_window_stats(item, *args).reset_time
            for each in (limiter, auth_limiter, public_limiter)
        )
        response.headers["Retry-After"] = str(max(1, math.ceil(resets_at - time.time())))
    return response


class RateLimitMiddleware:
    """slowapi's SlowAPIMiddleware (0.1.x), without its way of ending answers: that one finishes
    an answer that broke off as if it were whole, so a cut-off file looked downloaded. slowapi's
    other one, SlowAPIASGIMiddleware, sends the headers again with every piece of a file.
    Neither adds rate-limit headers here: they are off in every limiter."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            app = scope["app"]
            each = app.state.limiter
            handler = _find_route_handler(app.routes, scope)
            if each.enabled and not _should_exempt(each, handler):
                refused, _ = sync_check_limits(each, Request(scope), handler, app)
                if refused is not None:
                    await refused(scope, receive, send)
                    return
        await self.app(scope, receive, send)
