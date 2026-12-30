"""What an AI call costs, and the meter that notes every call (tracker row 109)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai_costs import PRICES, cost_usd, price_for, result_cost
from app.services.ai_meter import AiMeter
from app.workers.llm_providers import (
    LLMPermanentError,
    LLMResult,
    LLMUnusableResponseError,
    UsagePart,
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

    def test_opus_5_6_matches_anthropics_model_page(self):
        # https://platform.claude.com/docs/en/models/opus-5-6/overview, checked 2026-12-30.
        p = PRICES["claude-opus-5-6"]
        assert (p.input, p.cache_write, p.cache_read, p.output) == (
            Decimal("4"),
            Decimal("5"),
            Decimal("0.20"),
            Decimal("20"),
        )

    def test_the_default_model_has_a_price(self, monkeypatch):
        # Without one, the admin panel can't say what the drafts cost.
        from app.core.config import Settings

        monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
        assert price_for(Settings(_env_file=None).anthropic_model) is not None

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


# --- Code review fixes (2026-12-15) -------------------------------------------


def _iteration(kind, model, tin, tout, cw=0, cr=0):
    return SimpleNamespace(
        type=kind,
        model=model,
        input_tokens=tin,
        output_tokens=tout,
        cache_creation_input_tokens=cw,
        cache_read_input_tokens=cr,
    )


def _fallback_block(category):
    return SimpleNamespace(type="fallback", trigger=SimpleNamespace(category=category))


def _fell_back(first_category, first_output=0):
    """Opus 5.5 declined; Sonnet 5.5 answered (the shape in Anthropic's refusal docs)."""
    response = _anthropic_response(
        [_fallback_block(first_category), _text("the draft")], model="claude-sonnet-5-5"
    )
    response.usage = SimpleNamespace(
        input_tokens=400,
        output_tokens=300,
        iterations=[
            _iteration("message", "claude-opus-5-5", 500, first_output),
            _iteration("fallback_message", "claude-sonnet-5-5", 400, 300),
        ],
    )
    response.stop_details = None
    return response


class TestRefusalBilling:
    """https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback, "How
    refusals are billed" and "Billing and rate limits" (checked 2026-12-15)."""

    async def test_a_free_refusal_then_fallback_bills_only_the_fallback(self):
        result = await _generate(_FakeAnthropic(_fell_back("cyber")))
        assert result.billed_parts == (UsagePart("claude-sonnet-5-5", 400, 300, 0, 0),)
        # 400 × $2 + 300 × $10 per million, at Sonnet 5.5's rates.
        assert result_cost(result) == Decimal("0.003800")

    async def test_a_billed_category_refusal_is_paid_at_its_own_models_rates(self):
        result = await _generate(_FakeAnthropic(_fell_back("bio")))
        assert [p.model for p in result.billed_parts] == ["claude-opus-5-5", "claude-sonnet-5-5"]
        # 500 × $4 (Opus) + 0.0038 (Sonnet).
        assert result_cost(result) == Decimal("0.005800")

    async def test_a_refusal_after_some_output_is_billed(self):
        result = await _generate(_FakeAnthropic(_fell_back("cyber", first_output=50)))
        assert len(result.billed_parts) == 2

    async def test_a_free_refusal_with_no_fallback_costs_nothing(self):
        response = _anthropic_response([], stop_reason="refusal")
        response.usage = SimpleNamespace(input_tokens=412, output_tokens=0)
        response.stop_details = SimpleNamespace(category="general_harms")
        with pytest.raises(LLMUnusableResponseError) as caught:
            await _generate(_FakeAnthropic(response))
        assert caught.value.result.billed_parts == ()
        assert result_cost(caught.value.result) == 0

    async def test_a_billed_refusal_with_no_fallback_is_billed(self):
        response = _anthropic_response([], stop_reason="refusal")
        response.usage = SimpleNamespace(input_tokens=412, output_tokens=0)
        response.stop_details = SimpleNamespace(category="reasoning_extraction")
        with pytest.raises(LLMUnusableResponseError) as caught:
            await _generate(_FakeAnthropic(response))
        assert caught.value.result.billed_parts is None
        assert result_cost(caught.value.result) == Decimal("0.001648")

    async def test_an_ordinary_reply_is_priced_from_its_usage(self):
        result = await _generate(_FakeAnthropic(_anthropic_response([_text("hi")])))
        assert result.billed_parts is None
        assert result_cost(result) == Decimal("0.001400")  # 100 × $4 + 50 × $20

    def test_an_unpriced_attempt_makes_the_whole_cost_unknown(self):
        result = LLMResult(
            "x",
            1,
            1,
            "claude-sonnet-5-5",
            billed_parts=(
                UsagePart("claude-opus-4-8", 10, 10),
                UsagePart("claude-sonnet-5-5", 10, 10),
            ),
        )
        assert result_cost(result) is None


class TestStoppedWaiting:
    async def test_a_cloud_call_we_stopped_waiting_for_has_an_unknown_cost(self):
        import asyncio

        meter = AiMeter("rule_suggestions", None)
        with pytest.raises(TimeoutError):
            await meter.generate(_provider(error=TimeoutError()), "s")
        with pytest.raises(asyncio.CancelledError):
            await meter.generate(_provider("gemini", error=asyncio.CancelledError()), "s")
        assert [(c.outcome, c.cost) for c in meter.calls] == [
            ("abandoned", None),
            ("abandoned", None),
        ]
        assert meter.total_cost() is None

    async def test_the_local_gateway_timing_out_costs_nothing(self):
        meter = AiMeter("draft", None)
        with pytest.raises(TimeoutError):
            await meter.generate(_provider("gateway", error=TimeoutError()), "s")
        assert [(c.outcome, c.cost) for c in meter.calls] == [("error", 0)]

    async def test_an_unusable_reply_with_no_counts_has_an_unknown_cost(self):
        meter = AiMeter("draft", None)
        with pytest.raises(LLMUnusableResponseError):
            await meter.generate(
                _provider("gemini", error=LLMUnusableResponseError("cut off")), "s"
            )
        assert [(c.outcome, c.cost) for c in meter.calls] == [("unusable", None)]

    async def test_billed_attempts_tokens_are_what_is_recorded(self):
        meter = AiMeter("draft", None)
        result = LLMResult(
            "x",
            400,
            300,
            "claude-sonnet-5-5",
            billed_parts=(
                UsagePart("claude-opus-5-5", 500, 0, 0, 0),
                UsagePart("claude-sonnet-5-5", 400, 300, 0, 0),
            ),
        )
        await meter.generate(_provider(result=result), "s")
        assert meter.calls[0].tokens == (900, 300, 0, 0)
