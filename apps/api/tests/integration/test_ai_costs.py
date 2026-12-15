"""AI costs (tracker row 109): every call recorded, shown on the admin panel, never to users."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.admin.ai_costs import ai_cost_report
from app.models import AiCall, Diary, Entry, LLMGeneration
from app.workers.llm_providers import LLMPermanentError, LLMResult, LLMUnusableResponseError
from tests.integration.admin_helpers import admin_sign_in, make_admin
from tests.integration.test_ai_drafts import _REPLY, _owner_with_entry, _run_draft, _unconfigured


def _replies(*replies) -> MagicMock:
    """Anthropic answering each call with the next reply (text, or an error to raise)."""
    queue = list(replies)

    async def generate(system_prompt, diary_context, entry_data):
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(
            raw_text=reply,
            input_tokens=1000,
            output_tokens=500,
            model="claude-opus-5-5",
            cache_write_tokens=0,
            cache_read_tokens=2000,
        )

    p = MagicMock()
    p.name = "anthropic"
    p.is_configured.return_value = True
    p.generate = AsyncMock(side_effect=generate)
    return p


# 1000 × $4 + 500 × $20 + 2000 × $0.20 per million.
ONE_CALL = Decimal("0.014400")


async def _calls(db: AsyncSession) -> list[AiCall]:
    result = await db.execute(
        select(AiCall).order_by(AiCall.created_at).execution_options(populate_existing=True)
    )
    return list(result.scalars())


async def _generation(db: AsyncSession, entry_id: uuid.UUID) -> LLMGeneration:
    result = await db.execute(
        select(LLMGeneration)
        .where(LLMGeneration.entry_id == entry_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


# ---------------------------------------------------------------------------
# Drafts
# ---------------------------------------------------------------------------


async def test_a_draft_records_its_call_and_cost(db_url: str, db_session: AsyncSession) -> None:
    _, entry = await _owner_with_entry(db_session)
    await _run_draft(db_url, entry.id, _replies(_REPLY))

    (call,) = await _calls(db_session)
    assert (call.purpose, call.mode, call.provider, call.model, call.outcome) == (
        "draft",
        "events",
        "anthropic",
        "claude-opus-5-5",
        "answered",
    )
    assert (call.input_tokens, call.output_tokens) == (1000, 500)
    assert (call.cache_write_tokens, call.cache_read_tokens) == (0, 2000)
    assert call.cost_usd == ONE_CALL
    assert call.estimated is False
    assert call.diary_id == entry.diary_id
    assert (await _generation(db_session, entry.id)).cost_usd == ONE_CALL


async def test_a_retry_is_a_second_call_and_the_draft_costs_both(
    db_url: str, db_session: AsyncSession
) -> None:
    _, entry = await _owner_with_entry(db_session)
    await _run_draft(db_url, entry.id, _replies("not json at all", _REPLY))

    calls = await _calls(db_session)
    assert [c.outcome for c in calls] == ["answered", "answered"]
    assert (await _generation(db_session, entry.id)).cost_usd == 2 * ONE_CALL


async def test_an_unusable_reply_is_billed(db_url: str, db_session: AsyncSession) -> None:
    _, entry = await _owner_with_entry(db_session)
    billed = LLMResult("", 1000, 500, "claude-opus-5-5", 0, 2000)
    await _run_draft(
        db_url, entry.id, _replies(LLMUnusableResponseError("stop_reason=refusal", billed))
    )

    (call,) = await _calls(db_session)
    assert (call.outcome, call.cost_usd) == ("unusable", ONE_CALL)
    gen = await _generation(db_session, entry.id)
    assert (gen.status, gen.cost_usd) == ("failed", ONE_CALL)


async def test_calls_that_never_answered_cost_nothing(
    db_url: str, db_session: AsyncSession
) -> None:
    _, entry = await _owner_with_entry(db_session)
    gemini = _replies(LLMPermanentError("bad key"))
    gemini.name = "gemini"
    await _run_draft(db_url, entry.id, _replies(LLMPermanentError("bad key")), gemini)

    calls = await _calls(db_session)
    assert [(c.provider, c.outcome, c.cost_usd) for c in calls] == [
        ("anthropic", "error", 0),
        ("gemini", "error", 0),
    ]
    assert (await _generation(db_session, entry.id)).cost_usd == 0


async def test_cost_outlives_the_entry_and_the_diary(db_url: str, db_session: AsyncSession) -> None:
    _, entry = await _owner_with_entry(db_session)
    await _run_draft(db_url, entry.id, _replies(_REPLY), _unconfigured())

    await db_session.execute(delete(Entry).where(Entry.id == entry.id))
    await db_session.commit()
    (call,) = await _calls(db_session)
    assert call.diary_id == entry.diary_id

    await db_session.execute(delete(Diary).where(Diary.id == entry.diary_id))
    await db_session.commit()
    (call,) = await _calls(db_session)
    assert call.diary_id is None
    assert call.cost_usd == ONE_CALL


# ---------------------------------------------------------------------------
# Users never see a cost
# ---------------------------------------------------------------------------


def _property_names(schema: object) -> set[str]:
    names: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                names |= set(value)
            names |= _property_names(value)
    elif isinstance(schema, list):
        for item in schema:
            names |= _property_names(item)
    return names


async def test_no_user_api_has_a_cost_or_usage_field(client) -> None:
    """Costs are the service's, not the user's (Andrew, 2026-12-15): no response a user can
    get names a cost, a price or the AI's token use."""
    schema = client._transport.app.openapi()
    words = ("cost", "price", "usd", "input_tokens", "output_tokens", "cache_")
    leaks = {n for n in _property_names(schema) if any(w in n.lower() for w in words)}
    assert not leaks, leaks
    assert _property_names(schema), "the schema has no properties: the check checks nothing"


# ---------------------------------------------------------------------------
# The admin panel
# ---------------------------------------------------------------------------


def ai_cost_report_for_test(sync_engine):
    with Session(sync_engine) as db:
        return ai_cost_report(db, datetime.now(UTC))


def _add(sync_engine, when: datetime, **kw) -> None:
    values = {
        "purpose": "draft",
        "mode": "events",
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "outcome": "answered",
        "input_tokens": 1000,
        "output_tokens": 500,
        "cost_usd": Decimal("0.014"),
        "created_at": when,
        **kw,
    }
    with Session(sync_engine) as db:
        db.add(AiCall(**values))
        db.commit()


async def test_ai_costs_page_requires_sign_in(admin_client) -> None:
    r = await admin_client.get("/ai-costs")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_ai_costs_page_shows_totals_months_models_and_estimates(
    admin_client, sync_engine
) -> None:
    make_admin(sync_engine)
    now = datetime.now(UTC)
    _add(sync_engine, now)
    _add(sync_engine, now, outcome="error", input_tokens=None, output_tokens=None, cost_usd=0)
    _add(
        sync_engine,
        now,
        provider="gemini",
        model="gemini-2.5-flash",
        cost_usd=None,
    )
    _add(sync_engine, now - timedelta(days=400), cost_usd=Decimal("0.5"), estimated=True)
    _add(sync_engine, now, purpose="rule_suggestions", mode=None, cost_usd=Decimal("0.002"))
    _add(
        sync_engine, now, outcome="abandoned", input_tokens=None, output_tokens=None, cost_usd=None
    )
    await admin_sign_in(admin_client)

    r = await admin_client.get("/ai-costs")
    assert r.status_code == 200
    html = r.text
    assert "<h1>AI costs</h1>" in html
    # Today: $0.014 + $0 + $0.002 (Gemini has no known price and is counted apart).
    assert "$0.0160" in html
    # All time adds the estimate from over a year ago.
    assert "$0.5160" in html
    assert "Rule suggestions" in html
    assert "no price" in html
    # Today: answered, error, Gemini (no price), rule suggestions and one stopped waiting.
    report = ai_cost_report_for_test(sync_engine)
    today = report.totals[0]
    assert (today.calls, today.billed, today.unpriced, today.abandoned) == (5, 3, 1, 1)
    assert "Estimated, from before 2026-12-15: 1 call ($0.5000)" in html
    assert 'href="/ai-costs"' in html


async def test_home_card_shows_the_months_cost(admin_client, sync_engine) -> None:
    make_admin(sync_engine)
    _add(sync_engine, datetime.now(UTC), cost_usd=Decimal("1.25"))
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "AI cost this month" in r.text
    assert "$1.25" in r.text
