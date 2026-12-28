"""AI call numbers for Grafana (tracker row 135 item 4): counts, time, tokens and cost.

`AiMeter` calls `record_ai_call` once per provider call. The labels are only provider, model,
outcome, kind and token direction (`ALLOWED_AI_METRIC_ATTRIBUTES`, enforced by a View in
`app.core.telemetry`): never a prompt, a reply, a diary, an entry or a person. With telemetry
off, nothing is recorded. Money is exact on the admin panel's AI costs page; these are for
speed and failures.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import structlog

log = structlog.get_logger()

AI_METER = "perfectday.ai"
CALLS = "pd.ai.calls"
DURATION = "pd.ai.call.duration"
TOKENS = "pd.ai.tokens"
COST = "pd.ai.cost_usd"
DURATION_BUCKETS = (1.0, 2.0, 5.0, 10.0, 20.0, 30.0, 60.0, 120.0)
OUTCOMES = ("answered", "unusable", "error", "abandoned")
_DIRECTIONS = ("in", "out", "cache_write", "cache_read")

_made: tuple[int, dict[str, Any]] | None = None  # (id of the meter provider, instruments)


def _instruments() -> dict[str, Any] | None:
    """The four instruments on the current meter provider; None when telemetry is off.

    Made again when the provider changes (tests turn telemetry on more than once)."""
    global _made
    from app.core.telemetry import current_meter_provider

    provider = current_meter_provider()
    if provider is None:
        return None
    if _made is None or _made[0] != id(provider):
        meter = provider.get_meter(AI_METER)
        _made = (
            id(provider),
            {
                CALLS: meter.create_counter(CALLS, description="AI provider calls"),
                DURATION: meter.create_histogram(
                    DURATION, unit="s", description="How long an AI provider call took"
                ),
                TOKENS: meter.create_counter(TOKENS, description="AI tokens billed"),
                COST: meter.create_counter(COST, description="AI cost, US dollars"),
            },
        )
    return _made[1]


def record_ai_call(
    kind: str,
    provider: str,
    model: str,
    outcome: str,
    seconds: float,
    tokens: tuple[int | None, int | None, int | None, int | None],
    cost: Decimal | None,
) -> None:
    """Add one call. Never raises: a number is not worth failing a draft over."""
    try:
        made = _instruments()
        if made is None:
            return
        base = {"kind": kind, "provider": provider, "model": model}
        made[CALLS].add(1, {**base, "outcome": outcome})
        made[DURATION].record(seconds, {**base, "outcome": outcome})
        for direction, count in zip(_DIRECTIONS, tokens, strict=True):
            if count is not None:
                made[TOKENS].add(count, {**base, "direction": direction})
        if cost is not None:  # unknown stays unknown, never recorded as free
            made[COST].add(float(cost), base)
    except Exception as e:  # noqa: BLE001
        log.warning("ai_metrics_not_recorded", error=type(e).__name__)


def prime_ai_metrics(kinds: tuple[str, ...]) -> None:
    """Start every call, token and cost series this process can make at 0, so the first
    real call counts.

    Prometheus's `increase()` cannot see a series' first value, and AI calls are rare (a
    few drafts a day, a restart on every deploy). Never raises."""
    try:
        made = _instruments()
        if made is None:
            return
        from app.core.config import get_settings

        settings = get_settings()
        providers = [("anthropic", settings.anthropic_model), ("gemini", settings.gemini_model)]
        if settings.llm_gateway_url:
            providers.append(("gateway", "gateway"))
        for kind in kinds:
            for provider, model in providers:
                base = {"kind": kind, "provider": provider, "model": model}
                for outcome in OUTCOMES:
                    made[CALLS].add(0, {**base, "outcome": outcome})
                # Tokens and cost too, or the first call's never reach a daily tile. Adding 0
                # records no call, so an unknown cost still never reads as free. The duration
                # histogram can't be primed without a made-up call: its first one is unseen.
                for direction in _DIRECTIONS:
                    made[TOKENS].add(0, {**base, "direction": direction})
                made[COST].add(0, base)
    except Exception as e:  # noqa: BLE001
        log.warning("ai_metrics_not_primed", error=type(e).__name__)
