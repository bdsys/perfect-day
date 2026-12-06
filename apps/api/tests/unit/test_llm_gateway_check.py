"""Unit tests: the 10-minute check that the gateway's perfect-day group is laptop-only (row 28)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app.admin.status_store import LLM_GATEWAY_CHECK
from app.workers.llm_gateway_check import run_check

NOW = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)
KEY = "sk-test-0123456789abcdef"


def _settings(url="http://litellm:4000/v1", key=KEY):
    return SimpleNamespace(llm_gateway_url=url, llm_gateway_key=key)


def _info(*entries):
    return {"data": [{"model_name": name, "model_info": {"id": mid}} for name, mid in entries]}


class Writes(list):
    async def __call__(self, key, value):
        self.append((key, value))


async def _run(handler, settings=None):
    writes = Writes()
    seen: list[httpx.Request] = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    settings = settings or _settings()
    with (
        patch("app.services.llm_gateway.get_settings", return_value=settings),
        patch("app.workers.llm_gateway_check.get_settings", return_value=settings),
    ):
        value = await run_check(
            transport=httpx.MockTransport(wrapped), now=NOW, write_status=writes
        )
    return value, writes, seen


async def test_not_set_up_writes_nothing():
    value, writes, seen = await _run(lambda r: httpx.Response(200), settings=_settings(url=""))
    assert value is None and writes == [] and seen == []


async def test_laptop_only_group_is_ok():
    body = _info(("perfect-day", "laptop-perfect-day"), ("perfect-day", "laptop-2"), ("chat", "x"))
    value, writes, seen = await _run(lambda r: httpx.Response(200, json=body))
    assert value == {"checked_at": NOW.isoformat(), "ok": True, "reason": None}
    assert writes == [(LLM_GATEWAY_CHECK, value)]
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"


async def test_cloud_deployment_in_group_fails():
    body = _info(("perfect-day", "laptop-perfect-day"), ("perfect-day", "anthropic-capped"))
    value, writes, _ = await _run(lambda r: httpx.Response(200, json=body))
    assert value["ok"] is False and value["reason"] == "not_laptop_only"
    assert writes == [(LLM_GATEWAY_CHECK, value)]


async def test_missing_group_fails():
    value, _, _ = await _run(lambda r: httpx.Response(200, json=_info(("chat", "laptop-chat"))))
    assert value["reason"] == "no_group"


async def test_entry_without_id_is_not_laptop():
    body = {"data": [{"model_name": "perfect-day", "model_info": {}}]}
    value, _, _ = await _run(lambda r: httpx.Response(200, json=body))
    assert value["reason"] == "not_laptop_only"


def _connect_error(request):
    raise httpx.ConnectError("refused", request=request)


def _timeout(request):
    raise httpx.ReadTimeout("slow", request=request)


@pytest.mark.parametrize(
    "handler,reason",
    [
        (_connect_error, "unreachable"),
        (_timeout, "unreachable"),
        (lambda r: httpx.Response(503), "unreachable"),
        (lambda r: httpx.Response(401), "error"),
        (lambda r: httpx.Response(200, content=b"<html>"), "error"),
        (lambda r: httpx.Response(200, json={"data": "nope"}), "error"),
    ],
)
async def test_unreachable_and_error(handler, reason):
    value, writes, _ = await _run(handler)
    assert value["ok"] is False and value["reason"] == reason
    assert writes == [(LLM_GATEWAY_CHECK, value)]


@pytest.mark.parametrize(
    "url", ["http://litellm:4000/v1", "http://litellm:4000/v1/", "http://litellm:4000"]
)
async def test_url_with_v1_suffix_checks_model_info(url):
    body = _info(("perfect-day", "laptop-perfect-day"))
    _, _, seen = await _run(lambda r: httpx.Response(200, json=body), settings=_settings(url=url))
    assert str(seen[0].url) == "http://litellm:4000/model/info"


def test_beat_schedule_has_the_check():
    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["check-llm-gateway"]
    assert entry["schedule"] == timedelta(minutes=10)
    assert entry["task"] == "app.workers.llm_gateway_check.check_llm_gateway"
