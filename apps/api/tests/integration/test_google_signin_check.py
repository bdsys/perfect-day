"""Google sign-in's token check (2026-12-23): off the event loop, and visible in traces.

google-auth checks the token with a blocking `requests` call to Google. Run on the event
loop, it held every other request on the API for as long as Google took (about 140 ms in
production); and `requests` is not instrumented, so traces showed a gap.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

from httpx import AsyncClient
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from tests.integration.test_telemetry_privacy import exported, traced  # noqa: F401  # fixtures

SLOW = 0.4  # seconds Google "takes"


def _slow_google(info: dict, entered: list[float]):
    def verify(*_args, **_kwargs):
        entered.append(time.monotonic())
        time.sleep(SLOW)  # blocking, as requests is
        return info

    return verify


async def test_a_google_sign_in_does_not_hold_other_requests(client: AsyncClient):
    info = {"sub": "g-offloop", "email": "offloop@example.com", "email_verified": True}
    entered: list[float] = []
    with patch(
        "app.routers.v1.auth.google_id_token.verify_oauth2_token",
        side_effect=_slow_google(info, entered),
    ):
        sign_in = asyncio.create_task(client.post("/v1/auth/social/google", json={"id_token": "t"}))
        for _ in range(200):  # until the check has started (on the loop, this waits it out)
            if entered:
                break
            await asyncio.sleep(0.01)
        other = await client.get("/healthz")
        answered = time.monotonic()
        r = await sign_in

    assert entered, "the Google check never ran"
    assert other.status_code == 200
    assert r.status_code == 200, r.text
    waited = answered - entered[0]
    assert waited < SLOW / 2, f"/healthz answered {waited:.2f} s after the Google check began"


async def test_the_google_check_shows_in_the_trace(traced: AsyncClient, exported):  # noqa: F811
    spans_out, _ = exported
    info = {"sub": "g-traced", "email": "traced@example.com", "email_verified": True}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        r = await traced.post("/v1/auth/social/google", json={"id_token": "t"})
    assert r.status_code == 200, r.text

    provider = trace.get_tracer_provider()
    assert provider.force_flush()  # type: ignore[attr-defined]
    spans = list(spans_out.get_finished_spans())
    server = next(s for s in spans if s.name == "POST /v1/auth/social/google")
    check = [s for s in spans if s.name == "Google sign-in check"]
    assert len(check) == 1
    assert check[0].kind == SpanKind.CLIENT
    assert check[0].parent is not None and check[0].parent.span_id == server.context.span_id
    assert dict(check[0].attributes or {}) == {"server.address": "www.googleapis.com"}
