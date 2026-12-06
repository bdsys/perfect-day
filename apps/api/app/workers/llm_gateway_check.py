"""Every 10 minutes: is the local gateway's perfect-day group laptop-only? (row 28)

Asks LiteLLM's ``/model/info`` which deployments sit behind ``perfect-day`` and records
the answer in ``admin_status`` (``llm_gateway_check``). Drafts use the gateway only while
the last answer is ok and under 30 minutes old, so a cloud model added to the group
stops new requests within one check. The admin container never needs the key: it reads
the row this writes.

https://docs.litellm.ai/docs/proxy/model_management
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import structlog

from app.core.config import get_settings
from app.services.llm_gateway import GATEWAY_MODEL, LAPTOP_PREFIX, WriteStatus, is_set_up
from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

log = structlog.get_logger()

_TIMEOUT = 5.0


def _info_url(url: str) -> str:
    base = url.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base + "/model/info"


async def _ask(transport: httpx.AsyncBaseTransport | None) -> str | None:
    """The reason the group is not usable, or None when it is laptop-only."""
    settings = get_settings()
    try:
        async with httpx.AsyncClient(transport=transport, timeout=_TIMEOUT) as client:
            response = await client.get(
                _info_url(settings.llm_gateway_url),
                headers={"Authorization": f"Bearer {settings.llm_gateway_key}"},
            )
    except httpx.HTTPError:
        return "unreachable"
    if response.status_code >= 500:
        return "unreachable"
    if response.status_code != 200:
        return "error"
    try:
        entries = response.json()["data"]
        group = [e for e in entries if e.get("model_name") == GATEWAY_MODEL]
        ids = [str((e.get("model_info") or {}).get("id") or "") for e in group]
    except (ValueError, KeyError, TypeError, AttributeError):
        return "error"
    if not group:
        return "no_group"
    if not all(i.startswith(LAPTOP_PREFIX) for i in ids):
        return "not_laptop_only"
    return None


async def run_check(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
    write_status: WriteStatus | None = None,
) -> dict | None:
    """Check and record. None, with nothing asked or written, when not set up."""
    if not is_set_up():
        return None
    reason = await _ask(transport)
    value = {
        "checked_at": (now or datetime.now(UTC)).isoformat(),
        "ok": reason is None,
        "reason": reason,
    }
    if reason:
        log.warning("llm_gateway_check_failed", reason=reason)
    else:
        log.info("llm_gateway_check_ok")
    from app.admin.status_store import LLM_GATEWAY_CHECK
    from app.services.llm_gateway import _write_status

    try:
        write = _write_status if write_status is None else write_status
        await write(LLM_GATEWAY_CHECK, value)
    except Exception as e:
        # Unwritten, the last row ages past 30 minutes and the gateway stops being used.
        log.warning("llm_gateway_check_write_failed", error=type(e).__name__)
    return value


@celery_app.task(name="app.workers.llm_gateway_check.check_llm_gateway")
def check_llm_gateway() -> None:
    run_sync(run_check())
