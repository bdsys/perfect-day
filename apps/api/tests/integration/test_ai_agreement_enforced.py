"""No AI for a diary until its owner has agreed (tracker row 112).

The owner's agreement governs the diary: a viewer or editor who has agreed does not
open it up. Drafting and the admin compare tool are covered here; rule suggestions in
test_rule_suggestions.py, beside their fixtures.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiCall, DiaryPermission, LLMGeneration, User
from app.services.llm_compare import compare_entries
from tests.fixtures.factories import make_diary, make_user
from tests.integration.test_ai_drafts import (
    _owner_with_entry,
    _provider,
    _reload,
    _run_draft,
    _used,
)
from tests.integration.test_llm_compare import FakeProvider, _entry, _good
from tests.integration.test_llm_compare import factory as factory  # noqa: F401 (fixture)


async def _unagree(db: AsyncSession, user: User) -> None:
    user.ai_agreed_at = None
    user.ai_agreement_version = None
    await db.commit()


async def _count(db: AsyncSession, model) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def test_no_draft_without_the_owners_agreement(db_url: str, db_session: AsyncSession):
    owner, entry = await _owner_with_entry(db_session)
    await _unagree(db_session, owner)
    viewer = await make_user(db_session)  # has agreed
    db_session.add(DiaryPermission(diary_id=entry.diary_id, user_id=viewer.id, role="editor"))
    await db_session.commit()
    anthropic = _provider()

    await _run_draft(db_url, entry.id, anthropic)

    anthropic.generate.assert_not_called()
    assert await _used(db_session, owner) == 0
    assert await _count(db_session, AiCall) == 0
    assert await _count(db_session, LLMGeneration) == 0
    after = await _reload(db_session, entry.id)
    assert (after.title, after.body_markdown) == (None, None)


async def test_regenerate_without_the_owners_agreement(db_url: str, db_session: AsyncSession):
    """A person's own Regenerate is refused the same way."""
    owner, entry = await _owner_with_entry(db_session)
    await _unagree(db_session, owner)
    anthropic = _provider()
    await _run_draft(db_url, entry.id, anthropic, trigger="regenerate")
    anthropic.generate.assert_not_called()
    assert await _used(db_session, owner) == 0


async def test_draft_after_agreeing(db_url: str, db_session: AsyncSession):
    owner, entry = await _owner_with_entry(db_session)
    await _unagree(db_session, owner)
    owner.ai_agreed_at = datetime.now(UTC)
    await db_session.commit()
    anthropic = _provider()

    await _run_draft(db_url, entry.id, anthropic)

    assert anthropic.generate.await_count == 1
    assert await _used(db_session, owner) == 1


async def test_compare_skips_unagreed_owners(db_session, factory):  # noqa: F811
    user = await make_user(db_session, ai_agreed=False)
    diary = await make_diary(db_session, user)
    await _entry(db_session, diary, days_ago=1)
    fake = FakeProvider([_good()])
    assert await compare_entries(5, provider=fake, session_factory=factory) == []
    assert fake.prompts == []
