"""Each account's agreement to the AI (tracker row 112).

Email sign-up requires it. Google sign-up and accounts from before row 112 start
without one and agree once through POST /v1/auth/ai-agreement, which keeps the first
time it was given.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_agreement import AI_TERMS_VERSION
from app.models import User
from tests.integration.photo_helpers import PASSWORD

REGISTER = "/v1/auth/register"
AGREE = "/v1/auth/ai-agreement"
ME = "/v1/auth/me"


async def _user(db: AsyncSession, email: str) -> User | None:
    db.expire_all()
    return (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()


async def _login(client: AsyncClient, email: str) -> dict[str, str]:
    r = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_sign_up_records_the_agreement(client: AsyncClient, db_session: AsyncSession):
    email = "agree-signup@example.com"
    r = await client.post(
        REGISTER, json={"email": email, "password": PASSWORD, "ai_agreement": True}
    )
    assert r.status_code == 201, r.text

    user = await _user(db_session, email)
    assert user is not None
    assert user.ai_agreed_at is not None
    assert user.ai_agreement_version == AI_TERMS_VERSION

    me = await client.get(ME, headers=await _login(client, email))
    assert me.status_code == 200
    assert me.json()["ai_agreed_at"] is not None


async def test_sign_up_without_the_agreement_is_refused(
    client: AsyncClient, db_session: AsyncSession
):
    for i, extra in enumerate(({}, {"ai_agreement": False}, {"ai_agreement": None})):
        email = f"agree-refused-{i}@example.com"
        r = await client.post(REGISTER, json={"email": email, "password": PASSWORD, **extra})
        assert r.status_code == 422, (extra, r.text)
        assert await _user(db_session, email) is None


async def test_google_sign_up_has_no_agreement_yet(client: AsyncClient):
    id_info = {"sub": "g-agree-1", "email": "agree-google@example.com", "email_verified": True}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=id_info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "t"})
    assert r.status_code == 200, r.text
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    me = await client.get(ME, headers=auth)
    assert me.status_code == 200
    assert me.json()["ai_agreed_at"] is None


async def test_agreeing_records_it_once(client: AsyncClient, db_session: AsyncSession, make_user):
    user = await make_user(email="agree-twice@example.com", password=PASSWORD, ai_agreed=False)
    assert user.ai_agreed_at is None
    auth = await _login(client, user.email)

    first = await client.post(AGREE, headers=auth)
    assert first.status_code == 200, first.text
    assert first.json()["ai_agreed_at"] is not None
    stored = await _user(db_session, user.email)
    assert stored is not None
    first_at = stored.ai_agreed_at
    assert stored.ai_agreement_version == AI_TERMS_VERSION

    # Pretend the first agreement was a day ago, so a second write would show.
    earlier = first_at - timedelta(days=1)
    await db_session.execute(update(User).where(User.id == user.id).values(ai_agreed_at=earlier))
    await db_session.commit()

    second = await client.post(AGREE, headers=auth)
    assert second.status_code == 200, second.text
    stored = await _user(db_session, user.email)
    assert stored is not None
    assert stored.ai_agreed_at == earlier
    assert datetime.fromisoformat(second.json()["ai_agreed_at"]) == earlier


async def test_agreeing_needs_sign_in(client: AsyncClient):
    r = await client.post(AGREE)
    assert r.status_code == 401


async def test_pending_deletion_account_may_agree(
    client: AsyncClient, db_session: AsyncSession, make_user
):
    """Uses the grace dependency like /me, so the screen never traps a pending account."""
    user = await make_user(email="agree-pending@example.com", password=PASSWORD, ai_agreed=False)
    auth = await _login(client, user.email)
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User)
        .where(User.id == user.id)
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()
    r = await client.post(AGREE, headers=auth)
    assert r.status_code == 200, r.text


async def test_existing_accounts_start_unagreed(make_user):
    user = await make_user(ai_agreed=False)
    assert user.ai_agreed_at is None
    assert user.ai_agreement_version is None
    agreed = await make_user()
    assert agreed.ai_agreed_at is not None


async def test_agreeing_drafts_the_entries_skipped_meanwhile(
    client: AsyncClient, db_session: AsyncSession
):
    """Entries made while the owner had not agreed got no draft (the worker skipped them).
    Agreeing queues their drafts, once, and only theirs."""
    from app.models import Entry, LLMGeneration
    from tests.fixtures.factories import make_diary, make_entry, make_event
    from tests.fixtures.factories import make_user as factory_user

    owner = await factory_user(db_session, email="agree-catchup@example.com", ai_agreed=False)
    diary = await make_diary(db_session, owner)

    async def entry(**kw) -> Entry:
        e = await make_entry(db_session, diary, title=None, body_markdown=None, **kw)
        await make_event(db_session, entry=e, payload={"summary": "Swim"})
        return e

    skipped = await entry()
    await entry(status="published")
    with_text = await make_entry(db_session, diary, body_markdown="We swam.")
    await make_event(db_session, entry=with_text, payload={"summary": "Swim"})
    tried = await entry()
    db_session.add(
        LLMGeneration(entry_id=tried.id, model="m", prompt_hash="h", status="failed", mode="events")
    )
    gone = await entry()
    gone.deleted_at = datetime.now(UTC)
    await make_entry(db_session, diary, title=None, body_markdown=None)  # no events: manual
    other = await factory_user(db_session, ai_agreed=False)
    await entry_in(db_session, await make_diary(db_session, other))
    await db_session.commit()

    auth = await _login(client, owner.email)
    with patch("app.workers.tasks.enqueue_entry_draft", new=AsyncMock()) as queued:
        r = await client.post(AGREE, headers=auth)
        assert r.status_code == 200, r.text
        assert [c.args[0] for c in queued.await_args_list] == [skipped.id]

        again = await client.post(AGREE, headers=auth)
        assert again.status_code == 200
        assert queued.await_count == 1


async def entry_in(db: AsyncSession, diary) -> None:
    from tests.fixtures.factories import make_entry, make_event

    e = await make_entry(db, diary, title=None, body_markdown=None)
    await make_event(db, entry=e, payload={"summary": "Swim"})


async def test_a_failed_queue_still_records_the_agreement(
    client: AsyncClient, db_session: AsyncSession, make_user
):
    user = await make_user(email="agree-queue-down@example.com", password=PASSWORD, ai_agreed=False)
    auth = await _login(client, user.email)
    with patch(
        "app.services.ai_catch_up.skipped_draft_entries",
        new=AsyncMock(side_effect=RuntimeError("down")),
    ):
        r = await client.post(AGREE, headers=auth)
    assert r.status_code == 200, r.text
    stored = await _user(db_session, user.email)
    assert stored is not None and stored.ai_agreed_at is not None
