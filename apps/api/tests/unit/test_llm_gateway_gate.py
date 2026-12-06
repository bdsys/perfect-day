"""Unit tests: may the local AI gateway be used right now? (tracker row 28)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from app.admin.status_store import LLM_GATEWAY, LLM_GATEWAY_CHECK
from app.services import llm_gateway
from app.services.llm_gateway import (
    SKIP_KEY,
    SKIP_SECONDS,
    gateway_usable,
    note_gateway_failure,
    reply_is_laptop,
)

NOW = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)


class FakeRedis:
    def __init__(self, skip: bool = False, fail: bool = False):
        self.skip = skip
        self.fail = fail
        self.set_calls: list[tuple] = []

    async def exists(self, key):
        if self.fail:
            raise ConnectionError("redis down")
        return 1 if (self.skip and key == SKIP_KEY) else 0

    async def set(self, key, value, ex=None):
        if self.fail:
            raise ConnectionError("redis down")
        self.set_calls.append((key, value, ex))


def reader(rows: dict):
    calls: list[str] = []

    async def read(key: str):
        calls.append(key)
        return rows.get(key)

    read.calls = calls  # type: ignore[attr-defined]
    return read


def good_rows(checked_ago: timedelta = timedelta(minutes=5), ok: bool = True) -> dict:
    return {
        LLM_GATEWAY: {"enabled": True},
        LLM_GATEWAY_CHECK: {
            "checked_at": (NOW - checked_ago).isoformat(),
            "ok": ok,
            "reason": None if ok else "unreachable",
        },
    }


@pytest.fixture
def set_up():
    with patch.object(llm_gateway, "is_set_up", return_value=True):
        yield


async def test_not_set_up_is_never_usable():
    read = reader(good_rows())
    with patch.object(llm_gateway, "is_set_up", return_value=False):
        assert not await gateway_usable(read_status=read, redis=FakeRedis(), now=NOW)
    assert read.calls == []


async def test_switch_off_or_missing_is_not_usable(set_up):
    rows = good_rows()
    del rows[LLM_GATEWAY]
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)
    rows[LLM_GATEWAY] = {"enabled": False}
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_switch_read_failure_counts_as_off(set_up):
    async def broken(key):
        raise RuntimeError("database down")

    assert not await gateway_usable(read_status=broken, redis=FakeRedis(), now=NOW)


async def test_on_without_any_check_is_not_usable(set_up):
    rows = {LLM_GATEWAY: {"enabled": True}}
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_on_with_fresh_ok_check_is_usable(set_up):
    rows = good_rows(checked_ago=timedelta(minutes=29))
    assert await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_stale_check_is_not_usable(set_up):
    rows = good_rows(checked_ago=timedelta(minutes=31))
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_failed_check_is_not_usable(set_up):
    rows = good_rows(ok=False)
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_unreadable_check_time_is_not_usable(set_up):
    rows = good_rows()
    rows[LLM_GATEWAY_CHECK]["checked_at"] = "not a time"
    assert not await gateway_usable(read_status=reader(rows), redis=FakeRedis(), now=NOW)


async def test_skip_key_blocks_use(set_up):
    assert not await gateway_usable(
        read_status=reader(good_rows()), redis=FakeRedis(skip=True), now=NOW
    )


async def test_redis_error_does_not_block_use(set_up):
    assert await gateway_usable(
        read_status=reader(good_rows()), redis=FakeRedis(fail=True), now=NOW
    )


def test_reply_is_laptop():
    assert reply_is_laptop({"x-litellm-model-id": "laptop-perfect-day"})
    assert reply_is_laptop(
        {"x-litellm-model-id": "laptop-perfect-day", "x-litellm-attempted-fallbacks": "0"}
    )
    assert not reply_is_laptop({})
    assert not reply_is_laptop({"x-litellm-model-id": "nuc-chat-0.8b"})
    assert not reply_is_laptop({"x-litellm-model-id": "gemini-free"})
    assert not reply_is_laptop(
        {"x-litellm-model-id": "laptop-perfect-day", "x-litellm-attempted-fallbacks": "1"}
    )
    assert not reply_is_laptop(
        {"x-litellm-model-id": "laptop-perfect-day", "x-litellm-attempted-fallbacks": "x"}
    )


async def test_timeout_starts_the_skip():
    redis = FakeRedis()
    await note_gateway_failure("timeout", redis=redis, write_status=None)
    assert redis.set_calls == [(SKIP_KEY, "1", SKIP_SECONDS)]
    assert SKIP_SECONDS == 600


async def test_other_failures_do_not_start_the_skip():
    redis = FakeRedis()
    for reason in ("unreachable", "fact_check", "not_json", "error", "unusable"):
        await note_gateway_failure(reason, redis=redis, write_status=None)
    assert redis.set_calls == []


async def test_not_laptop_marks_the_check_failed():
    written: list[tuple[str, dict]] = []

    async def write(key, value):
        written.append((key, value))

    await note_gateway_failure("not_laptop", redis=FakeRedis(), write_status=write)
    assert len(written) == 2
    key, value = written[0]
    assert key == LLM_GATEWAY_CHECK
    assert value["ok"] is False
    assert value["reason"] == "not_laptop"
    assert datetime.fromisoformat(value["checked_at"])
    # Final review I-3: a cloud reply turns the switch off until a person turns it on,
    # so a fallback added in LiteLLM can't leak once every 10-minute check.
    key, value = written[1]
    assert key == LLM_GATEWAY
    assert value["enabled"] is False
    assert value["auto_off"] == "not_laptop"
    assert datetime.fromisoformat(value["at"])


async def test_note_never_raises():
    async def broken_write(key, value):
        raise RuntimeError("database down")

    assert await note_gateway_failure("timeout", redis=FakeRedis(fail=True)) is None
    assert (
        await note_gateway_failure("not_laptop", redis=FakeRedis(), write_status=broken_write)
        is None
    )
