"""Counts every photo upload try by how it ended (app/services/upload_metrics.py).

Around the whole app rather than in the two routes: a rate limit, a refused sign-in and an
error nothing handled all answer before or outside a route's own code.
"""

from __future__ import annotations

import asyncio
import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.services.upload_metrics import Outcome, Sender, record_upload

_GUEST_PATH = re.compile(r"/v1/public/[^/]+/photos")


def _sender_of(scope: Scope) -> Sender | None:
    """Who is uploading; None when this request is not a photo upload."""
    if scope["type"] != "http" or scope["method"] != "POST":
        return None
    if scope["path"] == "/v1/photos":
        return "account"
    return "guest" if _GUEST_PATH.fullmatch(scope["path"]) else None


def _has_body(scope: Scope) -> bool:
    """False for the app's "did that photo arrive?", an upload with no photo in it, sent
    after an interruption (api.ts findUpload). Its usual answer, a 415, is not a failure."""
    headers = dict(scope["headers"])
    return b"transfer-encoding" in headers or headers.get(b"content-length", b"0") != b"0"


def _outcome_of(sender: Sender, status: int | None) -> Outcome:
    if status is None:
        return "error"
    if status in (408, 499):  # the guest's time ran out; the browser went away
        return "cut_off"
    if status == 503 and sender == "guest":  # "busy": the page sends it again (upload_slot)
        return "refused"
    if status >= 500:
        return "error"
    return "refused" if status >= 400 else "stored"


class UploadCountMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        sender = _sender_of(scope)
        if sender is None or not _has_body(scope):
            await self.app(scope, receive, send)
            return
        status: int | None = None

        async def noting_the_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, noting_the_status)
        except asyncio.CancelledError:
            record_upload(sender, "cut_off")
            raise
        except BaseException:
            record_upload(sender, "error")
            raise
        record_upload(sender, _outcome_of(sender, status))
