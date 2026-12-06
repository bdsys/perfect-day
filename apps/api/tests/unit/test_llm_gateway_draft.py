"""Unit tests: drafts try the local gateway first and fall through on any failure (row 28)."""

from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.workers.llm_providers import GatewayFailure, LLMResult
from tests.unit.test_llm_failover import (
    _VALID_LLM_RESULT,
    _ai_drafts_available,  # noqa: F401  (autouse fixture: the quota is covered elsewhere)
    _db_context,
    _make_entry_and_diary,
    _make_provider,
)

GATEWAY_RESULT = LLMResult(
    raw_text=json.dumps(
        {
            "title": "Laptop Day",
            "title_facts_used": [1],
            "body_markdown": "There was a Standup.",
            "facts_used": [1],
        }
    ),
    input_tokens=10,
    output_tokens=20,
    model="gateway:laptop-perfect-day",
)
NOT_JSON = LLMResult(
    raw_text="Sure! Here it is.",
    input_tokens=1,
    output_tokens=1,
    model="gateway:laptop-perfect-day",
)
BAD_FACTS = LLMResult(
    raw_text=json.dumps(
        {"title": "x", "title_facts_used": [9], "body_markdown": "y", "facts_used": [9]}
    ),
    input_tokens=1,
    output_tokens=1,
    model="gateway:laptop-perfect-day",
)


async def _run(chain, entry_id, ctx, **extra):
    note = AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch("app.workers.llm.db_session", return_value=ctx))
        stack.enter_context(
            patch("app.workers.llm.provider_chain", new=AsyncMock(return_value=chain))
        )
        stack.enter_context(patch("app.workers.llm.note_gateway_failure", new=note))
        stack.enter_context(patch("asyncio.sleep", new_callable=AsyncMock))
        for target, value in extra.items():
            stack.enter_context(patch(target, value))
        from app.workers.llm import generate_draft_for_entry

        await generate_draft_for_entry(entry_id)
    return note


def _generation_rows(ctx_db_add: MagicMock):
    from app.models import LLMGeneration

    return [c.args[0] for c in ctx_db_add.call_args_list if isinstance(c.args[0], LLMGeneration)]


def _setup(gateway_kwargs):
    entry_id, entry, diary = _make_entry_and_diary()
    gateway = _make_provider(name="gateway", **gateway_kwargs)
    anthropic = _make_provider(name="anthropic", result=_VALID_LLM_RESULT)
    gemini = _make_provider(name="gemini")
    ctx, entry_update = _db_context(entry, diary)
    return entry_id, ctx, entry_update, gateway, anthropic, gemini


async def _db_of(ctx):
    return await ctx.__aenter__()


async def test_gateway_draft_is_saved_with_its_model():
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup({"result": GATEWAY_RESULT})
    note = await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert entry_update.title == "Laptop Day"
    assert entry_update.body_source == "llm"
    anthropic.generate.assert_not_called()
    note.assert_not_called()
    rows = _generation_rows((await _db_of(ctx)).add)
    assert rows[-1].model == "gateway:laptop-perfect-day"
    assert rows[-1].status == "success"


@pytest.mark.parametrize("reason", ["unreachable", "error", "unusable", "not_laptop"])
async def test_gateway_failure_falls_through_to_anthropic(reason):
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup(
        {"side_effects": [GatewayFailure(reason)]}
    )
    note = await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert entry_update.title == "A Great Day"
    assert gateway.generate.call_count == 1
    assert anthropic.generate.call_count == 1
    note.assert_awaited_once_with(reason)
    rows = _generation_rows((await _db_of(ctx)).add)
    assert rows[-1].model == _VALID_LLM_RESULT.model


async def test_gateway_not_json_falls_through_without_retry():
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup({"result": NOT_JSON})
    note = await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert gateway.generate.call_count == 1
    assert entry_update.title == "A Great Day"
    note.assert_awaited_once_with("not_json")


async def test_gateway_fact_check_failure_falls_through():
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup({"result": BAD_FACTS})
    note = await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert gateway.generate.call_count == 1
    assert entry_update.title == "A Great Day"
    note.assert_awaited_once_with("fact_check")


async def test_gateway_timeout_falls_through_and_notes_it():
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup({})

    async def hang(*args):
        await asyncio.Event().wait()

    gateway.generate = AsyncMock(side_effect=hang)
    note = await _run(
        [gateway, anthropic, gemini], entry_id, ctx, **{"app.workers.llm.DRAFT_SECONDS": 0.01}
    )
    assert entry_update.title == "A Great Day"
    note.assert_awaited_once_with("timeout")


async def test_anthropic_citation_rule_unchanged_after_gateway():
    """Gateway fails; Anthropic then fails the fact check 3 times: Gemini is NOT tried."""
    entry_id, entry, diary = _make_entry_and_diary()
    gateway = _make_provider(name="gateway", side_effects=[GatewayFailure("unreachable")])
    anthropic = _make_provider(name="anthropic", result=BAD_FACTS)
    gemini = _make_provider(name="gemini")
    ctx, _ = _db_context(entry, diary)
    await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert anthropic.generate.call_count == 3
    gemini.generate.assert_not_called()


async def test_skip_active_goes_straight_to_anthropic():
    """With the gateway not usable (skip, switch off, stale check) it is never in the chain."""
    entry_id, entry, diary = _make_entry_and_diary()
    gateway = _make_provider(name="gateway", result=GATEWAY_RESULT)
    anthropic = _make_provider(name="anthropic", result=_VALID_LLM_RESULT)
    gemini = _make_provider(name="gemini")
    ctx, entry_update = _db_context(entry, diary)
    with (
        patch("app.services.llm_gateway.gateway_usable", new=AsyncMock(return_value=False)),
        patch("app.services.llm_gateway.GatewayProvider", return_value=gateway, create=True),
        patch("app.workers.llm.db_session", return_value=ctx),
        patch("app.workers.llm.AnthropicProvider", return_value=anthropic),
        patch("app.workers.llm.GeminiProvider", return_value=gemini),
    ):
        from app.workers.llm import generate_draft_for_entry

        await generate_draft_for_entry(entry_id)
    gateway.generate.assert_not_called()
    assert entry_update.title == "A Great Day"


async def test_provider_chain_order():
    from app.services.llm_gateway import provider_chain

    anthropic = _make_provider(name="anthropic")
    gemini = _make_provider(name="gemini")
    unconfigured = _make_provider(name="gemini", configured=False)
    gateway = _make_provider(name="gateway")
    with (
        patch("app.services.llm_gateway.gateway_usable", new=AsyncMock(return_value=True)),
        patch("app.workers.llm_providers.GatewayProvider", return_value=gateway),
    ):
        chain = await provider_chain(cloud=[anthropic, gemini])
        assert [p.name for p in chain] == ["gateway", "anthropic", "gemini"]
        chain = await provider_chain(cloud=[anthropic, unconfigured])
        assert [p.name for p in chain] == ["gateway", "anthropic"]
    with patch("app.services.llm_gateway.gateway_usable", new=AsyncMock(return_value=False)):
        chain = await provider_chain(cloud=[anthropic, gemini])
        assert [p.name for p in chain] == ["anthropic", "gemini"]


# ---------------------------------------------------------------------------
# Final review I-1 / I-2: any oddly shaped laptop answer goes on to Anthropic
# ---------------------------------------------------------------------------


def _raw(payload) -> LLMResult:
    return LLMResult(
        raw_text=json.dumps(payload), input_tokens=1, output_tokens=1,
        model="gateway:laptop-perfect-day",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "T", "body_markdown": "b", "facts_used": [1], "title_facts_used": None},
        {"title": "T", "body_markdown": ["b"], "facts_used": [1], "title_facts_used": [1]},
        {"title": "T", "body_markdown": "b", "facts_used": "1", "title_facts_used": [1]},
        {},
        {"entry": "There was a Standup."},
        {"title": "Park"},
        {"title": "T", "body_markdown": "   ", "facts_used": [1], "title_facts_used": [1]},
        {"title": 5, "body_markdown": "There was a Standup.", "facts_used": [1]},
        [1, 2],
    ],
)
async def test_malformed_or_empty_gateway_answer_falls_through(payload):
    entry_id, ctx, entry_update, gateway, anthropic, gemini = _setup({"result": _raw(payload)})
    note = await _run([gateway, anthropic, gemini], entry_id, ctx)
    assert anthropic.generate.call_count == 1
    assert entry_update.title == "A Great Day"
    assert entry_update.body_source == "llm"
    assert note.await_count == 1
    assert note.await_args.args[0] in ("unusable", "not_json", "fact_check")
