"""What an AI call costs, in US dollars (tracker row 109). Admin only: never shown to users.

Prices are per million tokens, from Anthropic's pricing page
(https://platform.claude.com/docs/en/about-claude/pricing), checked 2026-12-15. A cache write
is the 5-minute kind (`cache_control: ephemeral`, the only kind the app asks for).

- A model not listed here costs None ("not known"), never 0: the admin page counts those calls
  apart, so a missing price shows instead of hiding.
- The local gateway (row 28, model ids "gateway:...") runs on Andrew's own hardware: 0.
- Gemini is not listed: no Gemini key is set in production (row 83), and its price was not
  checked. Add it here, from Google's own page, before turning it on.

When a price changes, add the new one here; rows already written keep the cost they were
given, so past months stay right.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.workers.llm_providers import LLMResult

PRICES_CHECKED = "2026-12-15"
MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    input: Decimal
    cache_write: Decimal
    cache_read: Decimal
    output: Decimal


# Model id (no date suffix) → price per million tokens.
PRICES: dict[str, Price] = {
    "claude-opus-5-6": Price(Decimal("4"), Decimal("5"), Decimal("0.20"), Decimal("20")),
    "claude-opus-5-5": Price(Decimal("4"), Decimal("5"), Decimal("0.20"), Decimal("20")),
    "claude-opus-5": Price(Decimal("5"), Decimal("6.25"), Decimal("0.50"), Decimal("25")),
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("2.50"), Decimal("0.10"), Decimal("10")),
    "claude-sonnet-5": Price(Decimal("2"), Decimal("2.50"), Decimal("0.20"), Decimal("10")),
    "claude-haiku-4-5": Price(Decimal("1"), Decimal("1.25"), Decimal("0.10"), Decimal("5")),
}

GATEWAY_PREFIX = "gateway:"


def price_for(model: str) -> Price | None:
    """The price of `model`, also when the API names it with a date suffix
    ("claude-opus-5-5-20261101"); the longest matching id wins, so "claude-opus-5-5-…"
    is never priced as "claude-opus-5"."""
    for known in sorted(PRICES, key=len, reverse=True):
        if model == known or model.startswith(known + "-"):
            # A date suffix is digits only: "claude-opus-5-something" is not Opus 5.
            rest = model[len(known) + 1 :]
            if model == known or rest.isdigit():
                return PRICES[known]
    return None


def cost_usd(
    model: str,
    *,
    input_tokens: int | None,
    output_tokens: int | None,
    cache_write_tokens: int | None = None,
    cache_read_tokens: int | None = None,
) -> Decimal | None:
    """The call's cost, or None when the model's price is not known."""
    if model.startswith(GATEWAY_PREFIX):
        return Decimal(0)
    price = price_for(model)
    if price is None:
        return None
    total = (
        (input_tokens or 0) * price.input
        + (cache_write_tokens or 0) * price.cache_write
        + (cache_read_tokens or 0) * price.cache_read
        + (output_tokens or 0) * price.output
    ) / MILLION
    return total.quantize(Decimal("0.000001"))


def result_cost(result: LLMResult) -> Decimal | None:
    """What a provider's answer cost: each billed attempt at its own model's rates, or None
    when one of them has no known price. No billed attempt costs 0 (a free refusal)."""
    parts = result.billed_parts
    if parts is None:
        return cost_usd(
            result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cache_write_tokens=result.cache_write_tokens,
            cache_read_tokens=result.cache_read_tokens,
        )
    total = Decimal(0)
    for part in parts:
        cost = cost_usd(
            part.model,
            input_tokens=part.input_tokens,
            output_tokens=part.output_tokens,
            cache_write_tokens=part.cache_write_tokens,
            cache_read_tokens=part.cache_read_tokens,
        )
        if cost is None:
            return None
        total += cost
    return total.quantize(Decimal("0.000001"))
