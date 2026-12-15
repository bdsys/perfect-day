"""What an AI call costs, and the meter that notes every call (tracker row 109)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai_costs import PRICES, cost_usd, price_for
from app.services.ai_meter import AiMeter
from app.workers.llm_providers import (
    LLMPermanentError,
    LLMResult,
    LLMUnusableResponseError,
)
from tests.unit.test_llm_providers import _anthropic_response, _FakeAnthropic, _generate, _text


class TestPrices:
    def test_opus_5_5_matches_anthropics_pricing_page(self):
        # https://platform.claude.com/docs/en/about-claude/pricing, checked 2026-12-15.
        p = PRICES["claude-opus-5-5"]
        assert (p.input, p.cache_write, p.cache_read, p.output) == (
            Decimal("4"),
            Decimal("5"),
            Decimal("0.20"),
            Decimal("20"),
        )

    def test_a_million_of_each_token_kind(self):
        assert cost_usd(
            "claude-opus-5-5",
            input_tokens=1_000_000,
            output_tokens=1_000_000,
            cache_write_tokens=1_000_000,
            cache_read_tokens=1_000_000,
        ) == Decimal("29.200000")

    def test_one_typical_draft(self):
        # 560 in, 375 out: about the average of production's drafts so far.
        assert cost_usd("claude-opus-5-5", input_tokens=560, output_tokens=375) == Decimal(
            "0.009740"
        )

    def test_missing_counts_count_as_none_used(self):
        assert cost_usd("claude-opus-5-5", input_tokens=None, output_tokens=None) == Decimal(
            "0.000000"
        )

    def test_a_dated_model_id_is_priced_as_its_model(self):
        assert price_for("claude-opus-5-5-20261101") is PRICES["claude-opus-5-5"]

    def test_the_longest_id_wins(self):
        # "claude-opus-5-5" must never be priced as "claude-opus-5".
        assert price_for("claude-opus-5-5") is PRICES["claude-opus-5-5"]
        assert price_for("claude-opus-5") is PRICES["claude-opus-5"]

    @pytest.mark.parametrize(
        "model", ["gemini-2.5-flash", "claude-opus-5-preview", "unknown", "claude-opus"]
    )
    def test_a_model_with_no_known_price_costs_none_not_zero(self, model):
        assert price_for(model) is None
        assert cost_usd(model, input_tokens=10, output_tokens=10) is None

    def test_the_local_gateway_is_free(self):
        assert cost_usd("gateway:qwen3-8b", input_tokens=10_000, output_tokens=10_000) == 0


def _provider(name="anthropic", *, result=None, error=None) -> MagicMock:
    p = MagicMock()
    p.name = name
    p.generate = AsyncMock(return_value=result, side_effect=error)
    return p


_OPUS = LLMResult("{}", 1000, 500, "claude-opus-5-5", cache_write_tokens=0, cache_read_tokens=0)


class TestMeter:
    async def test_an_answer_is_noted_with_its_tokens_and_cost(self):
        meter = AiMeter("draft", None)
        result = await meter.generate(_provider(result=_OPUS), "s", "c", "d")
        assert result is _OPUS
        (call,) = meter.calls
        assert (call.provider, call.model, call.outcome) == (
            "anthropic",
            "claude-opus-5-5",
            "answered",
        )
        assert call.cost == Decimal("0.014000")

    async def test_every_try_is_a_call(self):
        meter = AiMeter("draft", None)
        provider = _provider(result=_OPUS)
        for _ in range(3):
            await meter.generate(provider, "s", "c", "d")
        assert len(meter.calls) == 3
        assert meter.total_cost() == Decimal("0.042000")

    async def test_an_unusable_reply_is_billed_and_raised(self):
        billed = _OPUS._replace(raw_text="")
        meter = AiMeter("draft", None)
        with pytest.raises(LLMUnusableResponseError):
            await meter.generate(
                _provider(error=LLMUnusableResponseError("stop_reason=refusal", billed)), "s"
            )
        (call,) = meter.calls
        assert call.outcome == "unusable"
        assert call.cost == Decimal("0.014000")

    async def test_an_error_costs_nothing_and_names_the_configured_model(self, monkeypatch):
        settings = SimpleNamespace(anthropic_model="claude-opus-5-5", gemini_model="g")
        monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
        meter = AiMeter("draft", None)
        with pytest.raises(LLMPermanentError):
            await meter.generate(_provider(error=LLMPermanentError("bad key")), "s")
        (call,) = meter.calls
        assert (call.outcome, call.model, call.cost) == ("error", "claude-opus-5-5", 0)

    async def test_a_cancel_is_noted_too(self):
        import asyncio

        meter = AiMeter("rule_suggestions", None)
        with pytest.raises(asyncio.CancelledError):
            await meter.generate(_provider("gateway", error=asyncio.CancelledError()), "s")
        assert meter.calls[0].outcome == "error"

    async def test_one_unpriced_call_makes_the_total_unknown(self):
        meter = AiMeter("draft", None)
        await meter.generate(_provider(result=_OPUS), "s")
        await meter.generate(
            _provider("gemini", result=LLMResult("{}", 10, 10, "gemini-2.5-flash")), "s"
        )
        assert meter.total_cost() is None

    async def test_no_calls_cost_nothing(self):
        assert AiMeter("draft", None).total_cost() == 0

    async def test_save_never_raises(self):
        class Broken:
            async def __aenter__(self):
                raise RuntimeError("database down")

            async def __aexit__(self, *exc):
                return None

        meter = AiMeter("draft", None)
        await meter.generate(_provider(result=_OPUS), "s")
        await meter.save(Broken)
        assert meter.calls == []


class TestAnthropicUsage:
    async def test_cache_tokens_are_read(self):
        response = _anthropic_response([_text("hi")])
        response.usage = SimpleNamespace(
            input_tokens=100,
            output_tokens=50,
            cache_creation_input_tokens=2000,
            cache_read_input_tokens=3000,
        )
        result = await _generate(_FakeAnthropic(response))
        assert (result.cache_write_tokens, result.cache_read_tokens) == (2000, 3000)

    async def test_no_cache_fields_means_none(self):
        result = await _generate(_FakeAnthropic(_anthropic_response([_text("hi")])))
        assert (result.cache_write_tokens, result.cache_read_tokens) == (None, None)

    @pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
    async def test_an_unusable_reply_carries_what_was_billed(self, stop_reason):
        response = _anthropic_response([_text("half")], stop_reason=stop_reason)
        with pytest.raises(LLMUnusableResponseError) as caught:
            await _generate(_FakeAnthropic(response))
        assert caught.value.result is not None
        assert (caught.value.result.input_tokens, caught.value.result.output_tokens) == (100, 50)
        assert caught.value.result.raw_text == ""
