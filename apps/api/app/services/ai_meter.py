"""Count every AI call and what it cost (tracker row 109). Admin only.

A caller makes one meter per piece of work (a draft run, a rule-suggestion run), sends each
provider call through `meter.generate`, and saves the meter at the end. Each call becomes an
`ai_calls` row, retries and unusable replies included: a draft that took three tries costs
three calls. Nothing here is shown to users.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from decimal import Decimal

import structlog

from app.services.ai_costs import cost_usd
from app.workers.llm_providers import LLMProvider, LLMResult, LLMUnusableResponseError

log = structlog.get_logger()


@dataclass
class _Call:
    provider: str
    model: str
    outcome: str
    latency_ms: int
    result: LLMResult | None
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
        try:
            result = await provider.generate(*args)
        except LLMUnusableResponseError as e:
            self._note(provider, "unusable", started, e.result)
            raise
        except BaseException:
            # No reply (an outage, a timeout, a cancel): nothing billed.
            self._note(provider, "error", started, None)
            raise
        self._note(provider, "answered", started, result)
        return result

    def _note(
        self, provider: LLMProvider, outcome: str, started: float, result: LLMResult | None
    ) -> None:
        model = result.model if result is not None else _configured_model(provider)
        if result is None:
            cost: Decimal | None = Decimal(0)
        else:
            cost = cost_usd(
                result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cache_write_tokens=result.cache_write_tokens,
                cache_read_tokens=result.cache_read_tokens,
            )
        self.calls.append(
            _Call(
                provider=provider.name,
                model=model,
                outcome=outcome,
                latency_ms=int((time.monotonic() - started) * 1000),
                result=result,
                cost=cost,
            )
        )

    def total_cost(self) -> Decimal | None:
        """What every call so far cost; None if any was of a model with no known price."""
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
                    r = c.result
                    db.add(
                        AiCall(
                            purpose=self.purpose,
                            mode=self.mode,
                            provider=c.provider,
                            model=c.model,
                            outcome=c.outcome,
                            input_tokens=r.input_tokens if r else None,
                            output_tokens=r.output_tokens if r else None,
                            cache_write_tokens=r.cache_write_tokens if r else None,
                            cache_read_tokens=r.cache_read_tokens if r else None,
                            cost_usd=c.cost,
                            latency_ms=c.latency_ms,
                            diary_id=self.diary_id,
                        )
                    )
                await db.commit()
        except Exception as e:  # noqa: BLE001
            log.warning("ai_calls_not_saved", error=type(e).__name__, calls=len(calls))


def _configured_model(provider: LLMProvider) -> str:
    """The model a call meant to use when no reply named one."""
    from app.core.config import get_settings

    settings = get_settings()
    if provider.name == "anthropic":
        return settings.anthropic_model
    if provider.name == "gemini":
        return settings.gemini_model
    return provider.name
