"""The local AI gateway: may it be used right now? (tracker row 28)

Andrew's LiteLLM gateway, in front of models on his laptop, is tried before Anthropic
when all of these hold: it is set up (URL and key), the admin panel's switch is on,
the last check (a beat task every 10 minutes) found only laptop models behind the
``perfect-day`` group and is under 30 minutes old, and no timeout started a skip in
the last 10 minutes. Anything that cannot be read counts against using it, except
Redis: a Redis outage must not stop the gateway when everything else says yes.

Design: docs/superpowers/specs/2026-12-06-llm-gateway-design.md
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from app.core.config import get_settings

log = structlog.get_logger()

GATEWAY_MODEL = "perfect-day"
LAPTOP_PREFIX = "laptop-"
DRAFT_SECONDS: float = 90
RULES_SECONDS: float = 15
SKIP_KEY = "llm_gateway:skip"
SKIP_SECONDS = 600
CHECK_FRESH = timedelta(minutes=30)

ReadStatus = Callable[[str], Awaitable[dict | None]]
WriteStatus = Callable[[str, dict], Awaitable[None]]


def is_set_up() -> bool:
    settings = get_settings()
    return bool(settings.llm_gateway_url and settings.llm_gateway_key)


def reply_is_laptop(headers: Mapping[str, str]) -> bool:
    """LiteLLM names the deployment that answered; only a laptop one with no fallback counts.

    https://docs.litellm.ai/docs/proxy/response_headers
    """
    model_id = headers.get("x-litellm-model-id") or ""
    fallbacks = headers.get("x-litellm-attempted-fallbacks")
    if fallbacks not in (None, "", "0"):
        return False
    return model_id.startswith(LAPTOP_PREFIX)


async def _read_status(key: str) -> dict | None:
    from app.core.database import get_session_factory
    from app.models import AdminStatus

    async with get_session_factory()() as db:
        row = await db.get(AdminStatus, key)
        return dict(row.value) if row is not None else None


async def _write_status(key: str, value: dict) -> None:
    from app.admin.status_store import set_status_async
    from app.core.database import get_session_factory

    async with get_session_factory()() as db:
        await set_status_async(db, key, value, datetime.now(UTC))
        await db.commit()


def _check_is_good(check: dict | None, now: datetime) -> bool:
    if not check or check.get("ok") is not True:
        return False
    try:
        checked_at = datetime.fromisoformat(str(check.get("checked_at")))
    except ValueError:
        return False
    if checked_at.tzinfo is None:
        return False
    return now - checked_at < CHECK_FRESH


async def gateway_usable(
    *,
    read_status: ReadStatus | None = None,
    redis: Any = None,
    now: datetime | None = None,
) -> bool:
    from app.admin.status_store import LLM_GATEWAY, LLM_GATEWAY_CHECK

    if not is_set_up():
        return False
    read = read_status or _read_status
    now = now or datetime.now(UTC)
    try:
        switch = await read(LLM_GATEWAY)
        if not switch or switch.get("enabled") is not True:
            return False
        if not _check_is_good(await read(LLM_GATEWAY_CHECK), now):
            return False
    except Exception as e:
        log.warning("llm_gateway_status_unreadable", error=type(e).__name__)
        return False
    try:
        if redis is None:
            from app.core.dependencies import get_redis

            redis = get_redis()
        if await redis.exists(SKIP_KEY):
            return False
    except Exception as e:
        log.warning("llm_gateway_skip_unreadable", error=type(e).__name__)
    return True


async def note_gateway_failure(
    reason: str,
    *,
    redis: Any = None,
    write_status: WriteStatus | None = None,
) -> None:
    """Log why a request left the gateway; a timeout skips it for a while, a non-laptop
    reply marks the check failed so nothing more is sent until the next good check."""
    from app.admin.status_store import LLM_GATEWAY, LLM_GATEWAY_CHECK

    log.warning("llm_gateway_fell_through", reason=reason)
    try:
        if reason == "timeout":
            if redis is None:
                from app.core.dependencies import get_redis

                redis = get_redis()
            await redis.set(SKIP_KEY, "1", ex=SKIP_SECONDS)
        elif reason == "not_laptop":
            write = _write_status if write_status is None else write_status
            now = datetime.now(UTC).isoformat()
            await write(
                LLM_GATEWAY_CHECK, {"checked_at": now, "ok": False, "reason": "not_laptop"}
            )
            # And the switch goes off until a person turns it on again: the 10-minute
            # check cannot see a LiteLLM fallback, so it would otherwise clear this and
            # the next laptop failure could reach that model again (final review I-3).
            await write(LLM_GATEWAY, {"enabled": False, "auto_off": "not_laptop", "at": now})
            log.error("llm_gateway_switched_off", reason="not_laptop")
    except Exception as e:
        log.warning("llm_gateway_note_failed", reason=reason, error=type(e).__name__)


async def provider_chain(*, cloud: list | None = None) -> list:
    """The providers to try, in order: the gateway when usable, then the cloud ones.

    Callers pass their own Anthropic and Gemini instances (their tests patch them where
    the caller imports them); only configured providers are kept.
    """
    from app.workers.llm_providers import AnthropicProvider, GatewayProvider, GeminiProvider

    if cloud is None:
        cloud = [AnthropicProvider(), GeminiProvider()]
    chain: list = [GatewayProvider()] if await gateway_usable() else []
    chain.extend(cloud)
    return [p for p in chain if p.is_configured()]
