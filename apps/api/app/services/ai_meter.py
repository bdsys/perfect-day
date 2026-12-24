"""Count every AI call and what it cost (tracker row 109). Admin only.

A caller makes one meter per piece of work (a draft run, a rule-suggestion run), sends each
provider call through `meter.generate`, and saves the meter at the end. Each call becomes an
`ai_calls` row, retries and unusable replies included: a draft that took three tries costs
three calls. Nothing here is shown to users.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from decimal import Decimal

import structlog

from app.services.ai_costs import result_cost
from app.services.ai_metrics import record_ai_call
from app.workers.llm_providers import LLMProvider, LLMResult, LLMUnusableResponseError

log = structlog.get_logger()


@dataclass
class _Call:
    provider: str
    model: str
    outcome: str
    latency_ms: int
    tokens: tuple[int | None, int | None, int | None, int | None]  # in, out, cache write, read
    cost: Decimal | None


@dataclass
class AiMeter:
    purpose: str  # "draft" | "rule_suggestions"
    diary_id: uuid.UUID | None
    mode: str | None = None
    calls: list[_Call] = field(default_factory=list)

    async def generate(self, provider: LLMProvider, *args: str) -> LLMResult:
        """`provider.generate(*args)`, noting the call whatever happens; errors pass through."""
        started = time.monotonic()
        local = provider.name == "gateway"  # Andrew's own hardware: never billed
        try:
            result = await provider.generate(*args)
        except LLMUnusableResponseError as e:
            # Answered, so billed; a provider that gives no counts leaves the cost unknown.
            cost = result_cost(e.result) if e.result is not None else None
            self._note(provider, "unusable", started, e.result, Decimal(0) if local else cost)
            raise
        except (TimeoutError, asyncio.CancelledError):
            # We stopped waiting; a cloud provider may have run the call to the end and billed
            # it, so its cost is not known (code review, 2026-12-15).
            if local:
                self._note(provider, "error", started, None, Decimal(0))
            else:
                self._note(provider, "abandoned", started, None, None)
            raise
        except BaseException:
            # The provider said no (an outage, a bad key, a rate limit): nothing billed.
            self._note(provider, "error", started, None, Decimal(0))
            raise
        self._note(
            provider, "answered", started, result, Decimal(0) if local else result_cost(result)
        )
        return result

    def _note(
        self,
        provider: LLMProvider,
        outcome: str,
        started: float,
        result: LLMResult | None,
        cost: Decimal | None,
    ) -> None:
        call = _Call(
            provider=provider.name,
            model=result.model if result is not None else _configured_model(provider),
            outcome=outcome,
            latency_ms=int((time.monotonic() - started) * 1000),
            tokens=_billed_tokens(result),
            cost=cost,
        )
        self.calls.append(call)
        # Grafana's numbers (row 135): the configured model, so a dated name back from the
        # provider never makes new series; the ai_calls row keeps the exact one.
        record_ai_call(
            self.purpose,
            call.provider,
            _configured_model(provider),
            call.outcome,
            call.latency_ms / 1000,
            call.tokens,
            call.cost,
        )

    def total_cost(self) -> Decimal | None:
        """What every call so far cost; None if any one's cost is not known."""
        if any(c.cost is None for c in self.calls):
            return None
        return sum((c.cost for c in self.calls if c.cost is not None), Decimal(0))

    async def save(self, session: Callable[[], AbstractAsyncContextManager] | None = None) -> None:
        """Write the calls noted so far as `ai_calls` rows, in a session of its own (from
        `session`, by default the workers' one), and forget them. Never raises: a cost row is
        not worth failing a draft over."""
        if not self.calls:
            return
        from app.models import AiCall

        if session is None:
            from app.workers.utils import db_session

            session = db_session
        calls, self.calls = self.calls, []
        try:
            async with session() as db:
                for c in calls:
                    tin, tout, twrite, tread = c.tokens
                    db.add(
                        AiCall(
                            purpose=self.purpose,
                            mode=self.mode,
                            provider=c.provider,
                            model=c.model,
                            outcome=c.outcome,
                            input_tokens=tin,
                            output_tokens=tout,
                            cache_write_tokens=twrite,
                            cache_read_tokens=tread,
                            cost_usd=c.cost,
                            latency_ms=c.latency_ms,
                            diary_id=self.diary_id,
                        )
                    )
                await db.commit()
        except Exception as e:  # noqa: BLE001
            log.warning("ai_calls_not_saved", error=type(e).__name__, calls=len(calls))


def _billed_tokens(
    result: LLMResult | None,
) -> tuple[int | None, int | None, int | None, int | None]:
    """The tokens billed: every billed attempt's when the provider reports them apart."""
    if result is None:
        return (None, None, None, None)
    if result.billed_parts is None:
        return (
            result.input_tokens,
            result.output_tokens,
            result.cache_write_tokens,
            result.cache_read_tokens,
        )

    def total(values: list[int | None]) -> int | None:
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    parts = result.billed_parts
    return (
        total([p.input_tokens for p in parts]),
        total([p.output_tokens for p in parts]),
        total([p.cache_write_tokens for p in parts]),
        total([p.cache_read_tokens for p in parts]),
    )


def _configured_model(provider: LLMProvider) -> str:
    """The model a call meant to use when no reply named one."""
    from app.core.config import get_settings

    settings = get_settings()
    if provider.name == "anthropic":
        return settings.anthropic_model
    if provider.name == "gemini":
        return settings.gemini_model
    return provider.name
