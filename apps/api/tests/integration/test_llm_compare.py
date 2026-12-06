"""`llm compare`: the local model on real entries, writing nothing (row 28)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.models import AiDraftSpend, Entry, LLMGeneration
from app.services.llm_compare import compare_entries
from app.workers.llm_providers import GatewayFailure, LLMResult
from tests.fixtures.factories import make_diary, make_entry, make_event, make_user

MANAGE = Path(__file__).resolve().parents[4] / "scripts" / "manage.py"


def _good(title="Swim day"):
    return json.dumps(
        {
            "title": title,
            "title_facts_used": [1],
            "body_markdown": "There was Swim.",
            "facts_used": [1],
        }
    )


class FakeProvider:
    name = "gateway"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts: list[tuple[str, str, str]] = []

    def is_configured(self):
        return True

    async def generate(self, system, diary_context, entry_data):
        self.prompts.append((system, diary_context, entry_data))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(raw_text=reply, input_tokens=1, output_tokens=1, model="gateway:laptop-x")


@pytest.fixture
def factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False, class_=AsyncSession)


async def _entry(
    db, diary, *, days_ago, body=None, body_source="llm", events=True, gen=True, deleted=False
):
    entry = await make_entry(db, diary, entry_date=date(2026, 12, 1) - timedelta(days=days_ago))
    entry.title = f"Stored {days_ago}"
    entry.body_markdown = body or f"Stored body {days_ago}"
    entry.body_source = body_source
    if deleted:
        entry.deleted_at = datetime.now(UTC)
    if events:
        await make_event(
            db, entry=entry, payload={"summary": "Swim", "location": "", "start": {}, "end": {}}
        )
    if gen:
        db.add(
            LLMGeneration(
                entry_id=entry.id,
                model="claude-opus-5-5",
                prompt_hash="h",
                status="success",
                mode="events",
                created_at=datetime.now(UTC) - timedelta(days=days_ago),
            )
        )
    await db.commit()
    return entry


async def test_compare_uses_events_mode_even_for_a_parent_edited_entry(db_session, factory):
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    await _entry(db_session, diary, days_ago=1, body="PARENT WROTE THIS", body_source="user")
    fake = FakeProvider([_good()])
    rows = await compare_entries(5, provider=fake, session_factory=factory)
    assert len(rows) == 1
    system, context, data = fake.prompts[0]
    assert "PARENT WROTE THIS" not in context + data
    assert rows[0].stored_body == "PARENT WROTE THIS"


async def test_compare_reports_pass_and_fact_check_failure(db_session, factory):
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    await _entry(db_session, diary, days_ago=1)
    await _entry(db_session, diary, days_ago=2)
    await _entry(db_session, diary, days_ago=3)
    await _entry(db_session, diary, days_ago=4)
    bad = json.dumps(
        {"title": "x", "title_facts_used": [9], "body_markdown": "y", "facts_used": [9]}
    )
    fake = FakeProvider([_good("Local"), bad, "not json at all", GatewayFailure("unreachable")])
    rows = await compare_entries(10, provider=fake, session_factory=factory)
    assert [r.entry_date.day for r in rows] == [30, 29, 28, 27]  # newest generation first
    assert rows[0].passed and rows[0].local_title == "Local" and rows[0].reason is None
    assert not rows[1].passed and rows[1].reason.startswith("fact_check")
    assert rows[2].reason == "not_json"
    assert rows[3].reason == "unreachable"


async def test_compare_writes_nothing(db_session, factory):
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    entry = await _entry(db_session, diary, days_ago=1)
    before = (await db_session.execute(select(func.count()).select_from(LLMGeneration))).scalar()
    await compare_entries(5, provider=FakeProvider([_good("Local")]), session_factory=factory)
    async with factory() as db:
        after = (await db.execute(select(func.count()).select_from(LLMGeneration))).scalar()
        spends = (await db.execute(select(func.count()).select_from(AiDraftSpend))).scalar()
        stored = await db.get(Entry, entry.id)
    assert after == before
    assert spends == 0
    assert stored.title == "Stored 1" and stored.body_markdown == "Stored body 1"


async def test_compare_skips_entries_without_events_or_deleted(db_session, factory):
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    await _entry(db_session, diary, days_ago=1, events=False)
    await _entry(db_session, diary, days_ago=2, deleted=True)
    await _entry(db_session, diary, days_ago=3, gen=False)
    keep = await _entry(db_session, diary, days_ago=4)
    fake = FakeProvider([_good()])
    rows = await compare_entries(10, provider=fake, session_factory=factory)
    assert [r.entry_id for r in rows] == [keep.id]


@pytest.fixture
def manage(sync_engine, monkeypatch):
    spec = importlib.util.spec_from_file_location("manage_cli_llm", MANAGE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["manage_cli_llm"] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_make_session", lambda: Session(sync_engine))
    monkeypatch.setattr(module, "API_ENV_FILE", Path("/nonexistent/apps/api/.env"))
    return module


def test_cli_refuses_when_not_set_up(manage, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_gateway_url", "")
    result = CliRunner().invoke(manage.cli, ["llm", "compare"])
    assert result.exit_code == 1
    assert "The gateway is not set up (LLM_GATEWAY_URL, LLM_GATEWAY_KEY)." in result.output


def test_cli_refuses_when_check_fails(manage, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_gateway_url", "http://litellm:4000/v1")
    monkeypatch.setattr(get_settings(), "llm_gateway_key", "sk-test-0123456789abcdef")

    async def failed_check(**_):
        return {"checked_at": "x", "ok": False, "reason": "not_laptop_only"}

    monkeypatch.setattr("app.workers.llm_gateway_check.run_check", failed_check)
    result = CliRunner().invoke(manage.cli, ["llm", "compare"])
    assert result.exit_code == 1
    assert "not_laptop_only" in result.output


async def test_compare_skips_owners_who_are_not_active(db_session, factory):
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    await _entry(db_session, diary, days_ago=1)
    user.deleted_at = datetime.now(UTC)
    await db_session.commit()
    fake = FakeProvider([_good()])
    assert await compare_entries(5, provider=fake, session_factory=factory) == []
    assert fake.prompts == []
