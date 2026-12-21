"""Unit tests: the Resend sender and the log sender (row 127). No real network."""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import get_settings
from app.services.email.sender import (
    LogSender,
    OutgoingEmail,
    ResendSender,
    SendError,
    get_sender,
)

URL = "https://api.resend.com/emails"


def _msg() -> OutgoingEmail:
    return OutgoingEmail(
        to="a@x.com",
        subject="Hello",
        text="plain",
        html="<p>html</p>",
        headers={"List-Unsubscribe": "<https://x/u>"},
        idempotency_key="abc",
    )


def _sender(handler) -> ResendSender:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ResendSender("k", URL, client=client)


async def test_resend_sends_bearer_and_idempotency_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "re_1"})

    assert await _sender(handler).send(_msg()) == "re_1"
    req = seen[0]
    assert req.method == "POST"
    assert str(req.url) == URL
    assert req.headers["Authorization"] == "Bearer k"
    assert req.headers["Idempotency-Key"] == "abc"
    assert json.loads(req.content) == {
        "from": get_settings().email_from,
        "to": ["a@x.com"],
        "subject": "Hello",
        "text": "plain",
        "html": "<p>html</p>",
        "headers": {"List-Unsubscribe": "<https://x/u>"},
    }


@pytest.mark.parametrize(
    ("name", "limit"),
    [
        ("rate_limit_exceeded", "rate"),
        ("daily_quota_exceeded", "daily"),
        ("monthly_quota_exceeded", "monthly"),
        ("something_new", "rate"),  # an unknown 429 is treated as the per-second limit
    ],
)
async def test_resend_429_says_which_limit(name, limit):
    sender = _sender(lambda r: httpx.Response(429, json={"name": name}))
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert e.value.retryable
    assert e.value.limit == limit
    assert e.value.code == f"429:{name}"


async def test_resend_429_reads_retry_after():
    sender = _sender(
        lambda r: httpx.Response(
            429, json={"name": "rate_limit_exceeded"}, headers={"retry-after": "3"}
        )
    )
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert e.value.retry_after == 3.0


@pytest.mark.parametrize("value", [None, "soon", "-4", "nan"])
async def test_resend_429_without_a_usable_retry_after(value):
    headers = {} if value is None else {"retry-after": value}
    sender = _sender(
        lambda r: httpx.Response(429, json={"name": "rate_limit_exceeded"}, headers=headers)
    )
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert e.value.retry_after is None


async def test_resend_5xx_is_retryable():
    sender = _sender(lambda r: httpx.Response(503, json={"name": "application_error"}))
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert e.value.retryable and e.value.limit is None


async def test_resend_422_is_not_retryable():
    sender = _sender(lambda r: httpx.Response(422, json={"name": "validation_error"}))
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert not e.value.retryable and e.value.limit is None


async def test_network_error_is_retryable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with pytest.raises(SendError) as e:
        await _sender(handler).send(_msg())
    assert e.value.retryable and e.value.limit is None
    assert e.value.code == "network"


async def test_error_text_never_holds_body():
    body = {"name": "validation_error", "message": "Invalid to a@x.com plain <p>html</p>"}
    sender = _sender(lambda r: httpx.Response(422, json=body))
    with pytest.raises(SendError) as e:
        await sender.send(_msg())
    assert e.value.code == "422:validation_error"
    assert str(e.value) == "422:validation_error"
    assert "a@x.com" not in str(e.value) and "plain" not in str(e.value)


async def test_log_sender_returns_log_id():
    assert await LogSender().send(_msg()) == "log-abc"


def test_get_sender_without_key_is_log_sender(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "")
    get_settings.cache_clear()
    try:
        assert isinstance(get_sender(), LogSender)
        monkeypatch.setenv("RESEND_API_KEY", "k")
        get_settings.cache_clear()
        assert isinstance(get_sender(), ResendSender)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("env", "key", "expected"),
    [
        ("production", "", None),  # R18: never the log sender in production
        ("production", "k", ResendSender),
        ("dev", "", LogSender),
        ("test", "", LogSender),
        ("staging", "", None),  # only dev and test may log instead of sending
        ("staging", "k", ResendSender),
    ],
)
def test_get_sender_by_env_and_key(monkeypatch, env, key, expected):
    monkeypatch.setenv("ENV", env)
    monkeypatch.setenv("RESEND_API_KEY", key)
    get_settings.cache_clear()
    try:
        sender = get_sender()
        if expected is None:
            assert sender is None
        else:
            assert isinstance(sender, expected)
    finally:
        get_settings.cache_clear()
