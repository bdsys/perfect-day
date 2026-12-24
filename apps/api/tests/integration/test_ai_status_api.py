"""ai_status on entries and the per-diary status endpoint (row 38)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models import DiaryDraftView, DiaryPermission, Entry, LLMGeneration, User
from app.services.ai_draft_jobs import add_job, mark_started
from tests.fixtures.factories import make_diary, make_entry, make_user


@pytest.fixture(autouse=True)
def _wired(client: AsyncClient):
    """Point the worker's db_session() at the test database."""


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _queued(db: AsyncSession, entry) -> None:
    await add_job(db, entry.id)
    await db.commit()


async def _writing(db: AsyncSession, entry) -> None:
    job_id = await add_job(db, entry.id)
    await mark_started(db, job_id, entry.id)
    await db.commit()


async def test_list_reports_each_entry_status(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    q = await make_entry(db_session, diary)
    w = await make_entry(db_session, diary)
    n = await make_entry(db_session, diary)
    await _queued(db_session, q)
    await _writing(db_session, w)
    r = await client.get(f"/v1/diaries/{diary.id}/entries", headers=_auth(owner))
    assert r.status_code == 200
    got = {e["id"]: e["ai_status"] for e in r.json()}
    assert got == {str(q.id): "queued", str(w.id): "writing", str(n.id): None}


async def test_get_reports_writing_with_overlapping_jobs(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    e = await make_entry(db_session, diary)
    await _writing(db_session, e)
    await _queued(db_session, e)
    r = await client.get(f"/v1/entries/{e.id}", headers=_auth(owner))
    assert r.status_code == 200
    assert r.json()["ai_status"] == "writing"


async def test_get_without_job_is_null(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    e = await make_entry(db_session, await make_diary(db_session, owner))
    r = await client.get(f"/v1/entries/{e.id}", headers=_auth(owner))
    assert r.json()["ai_status"] is None


async def test_regenerate_returns_queued(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    e = await make_entry(db_session, await make_diary(db_session, owner))
    with patch("app.workers.tasks.generate_entry_draft"):
        r = await client.post(f"/v1/entries/{e.id}/regenerate", headers=_auth(owner))
    assert r.status_code == 200, r.text
    assert r.json()["ai_status"] == "queued"


async def test_status_endpoint_owner(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    other = await make_diary(db_session, await make_user(db_session))
    q = await make_entry(db_session, diary)
    w = await make_entry(db_session, diary)
    await make_entry(db_session, diary)  # no job
    elsewhere = await make_entry(db_session, other)
    await _queued(db_session, q)
    await _writing(db_session, w)
    await _queued(db_session, elsewhere)
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=_auth(owner))
    assert r.status_code == 200
    assert r.json()["entries"] == {str(q.id): "queued", str(w.id): "writing"}


async def test_status_endpoint_viewer_sees_nothing(client: AsyncClient, db_session: AsyncSession):
    # A viewer sees only published entries, whose AI result is always a suggestion
    # they cannot see, so an indicator would end with no visible change.
    owner = await make_user(db_session)
    viewer = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
    draft = await make_entry(db_session, diary, status="draft")
    pub = await make_entry(db_session, diary, status="published")
    await _queued(db_session, draft)
    await _queued(db_session, pub)
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=_auth(viewer))
    assert r.status_code == 200
    assert r.json() == {"entries": {}, "new_drafts": 0}


async def test_viewer_list_and_get_have_no_ai_status(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    viewer = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
    pub = await make_entry(db_session, diary, status="published")
    await _writing(db_session, pub)
    r = await client.get(f"/v1/diaries/{diary.id}/entries", headers=_auth(viewer))
    assert r.status_code == 200
    [listed] = r.json()
    assert listed["id"] == str(pub.id)
    assert "ai_status" not in listed
    r = await client.get(f"/v1/entries/{pub.id}", headers=_auth(viewer))
    assert r.status_code == 200
    assert "ai_status" not in r.json()
    # The owner still sees it.
    r = await client.get(f"/v1/entries/{pub.id}", headers=_auth(owner))
    assert r.json()["ai_status"] == "writing"


async def test_status_endpoint_excludes_trashed(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    e = await make_entry(db_session, diary)
    await _queued(db_session, e)
    e.deleted_at = datetime.now(UTC)
    await db_session.commit()
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=_auth(owner))
    assert r.json() == {"entries": {}, "new_drafts": 0}


async def test_status_endpoint_non_member_404(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    stranger = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=_auth(stranger))
    assert r.status_code == 404


# Row 100 (Andrew, 2026-12-07): "Draft (N)" counts only drafts this person hasn't seen yet.
# Seen = they opened the diary's Draft list after the draft was made (Andrew's pick). New = the
# AI finished writing it, or someone else made it, since then. A person's own drafts never count.
async def _success(db: AsyncSession, entry, at: datetime, status: str = "success") -> None:
    db.add(
        LLMGeneration(
            entry_id=entry.id,
            model="m",
            prompt_hash="h",
            status=status,
            mode="events",
            created_at=at,
        )
    )
    await db.commit()


async def _seen(db: AsyncSession, user: User, diary, at: datetime) -> None:
    db.add(DiaryDraftView(user_id=user.id, diary_id=diary.id, seen_at=at))
    await db.commit()


async def _made_by(db: AsyncSession, entry, user: User | None, at: datetime | None = None) -> None:
    entry.created_by_user_id = user.id if user else None
    if at is not None:
        entry.created_at = at
    await db.commit()


async def _new(client: AsyncClient, diary, user: User) -> int:
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=_auth(user))
    assert r.status_code == 200, r.text
    return r.json()["new_drafts"]


async def _family_diary_with_editor(db: AsyncSession):
    owner = await make_user(db, subscription_tier="family")
    editor = await make_user(db)
    diary = await make_diary(db, owner)
    db.add(DiaryPermission(diary_id=diary.id, user_id=editor.id, role="editor"))
    await db.commit()
    return owner, editor, diary


async def test_new_drafts_before_ever_looking(client: AsyncClient, db_session: AsyncSession):
    owner, editor, diary = await _family_diary_with_editor(db_session)
    now = datetime.now(UTC)
    ai_draft = await make_entry(db_session, diary)  # the AI wrote it: new
    await _success(db_session, ai_draft, now)
    by_editor = await make_entry(db_session, diary)  # someone else typed it: new
    await _made_by(db_session, by_editor, editor)
    mine = await make_entry(db_session, diary)  # the owner's own: never new
    await _made_by(db_session, mine, owner)
    await make_entry(db_session, diary)  # typed before creators were recorded: not new
    failed = await make_entry(db_session, diary)
    await _success(db_session, failed, now, status="failed")
    writing = await make_entry(db_session, diary)
    await _success(db_session, writing, now)
    await _writing(db_session, writing)  # still being written: the card says so instead
    published = await make_entry(db_session, diary, status="published")
    await _success(db_session, published, now)
    trashed = await make_entry(db_session, diary)
    await _success(db_session, trashed, now)
    trashed.deleted_at = now
    await db_session.commit()
    elsewhere = await make_entry(
        db_session, await make_diary(db_session, await make_user(db_session))
    )
    await _success(db_session, elsewhere, now)
    assert await _new(client, diary, owner) == 2


async def test_new_drafts_after_looking(client: AsyncClient, db_session: AsyncSession):
    owner, editor, diary = await _family_diary_with_editor(db_session)
    looked = datetime.now(UTC) - timedelta(hours=1)
    await _seen(db_session, owner, diary, looked)
    old_ai = await make_entry(db_session, diary)
    await _success(db_session, old_ai, looked - timedelta(minutes=5))
    new_ai = await make_entry(db_session, diary)
    await _success(db_session, new_ai, looked + timedelta(minutes=5))
    rewritten = await make_entry(db_session, diary)  # seen, then the AI wrote it again
    await _success(db_session, rewritten, looked - timedelta(minutes=5))
    await _success(db_session, rewritten, looked + timedelta(minutes=5))
    old_typed = await make_entry(db_session, diary)
    await _made_by(db_session, old_typed, editor, looked - timedelta(minutes=5))
    new_typed = await make_entry(db_session, diary)
    await _made_by(db_session, new_typed, editor, looked + timedelta(minutes=5))
    assert await _new(client, diary, owner) == 3


async def test_own_draft_the_ai_polished_is_not_new(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    mine = await make_entry(db_session, diary)
    await _made_by(db_session, mine, owner)
    await _success(db_session, mine, datetime.now(UTC))
    assert await _new(client, diary, owner) == 0


async def test_each_person_has_their_own_seen(client: AsyncClient, db_session: AsyncSession):
    owner, editor, diary = await _family_diary_with_editor(db_session)
    e = await make_entry(db_session, diary)
    await _success(db_session, e, datetime.now(UTC) - timedelta(minutes=1))
    r = await client.post(f"/v1/diaries/{diary.id}/drafts/seen", headers=_auth(owner))
    assert r.status_code == 204, r.text
    assert await _new(client, diary, owner) == 0
    assert await _new(client, diary, editor) == 1


async def test_marking_seen_again_moves_the_time(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _seen(db_session, owner, diary, datetime.now(UTC) - timedelta(days=1))
    owner_id, diary_id = owner.id, diary.id
    r = await client.post(f"/v1/diaries/{diary_id}/drafts/seen", headers=_auth(owner))
    assert r.status_code == 204
    db_session.expire_all()
    row = (
        await db_session.execute(
            select(DiaryDraftView).where(
                DiaryDraftView.user_id == owner_id, DiaryDraftView.diary_id == diary_id
            )
        )
    ).scalar_one()
    assert row.seen_at > datetime.now(UTC) - timedelta(minutes=1)


async def test_viewer_marking_seen_stores_nothing(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    viewer = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
    await db_session.commit()
    r = await client.post(f"/v1/diaries/{diary.id}/drafts/seen", headers=_auth(viewer))
    assert r.status_code == 204
    rows = (await db_session.execute(select(DiaryDraftView))).scalars().all()
    assert rows == []


async def test_marking_seen_on_a_stranger_diary_is_404(
    client: AsyncClient, db_session: AsyncSession
):
    diary = await make_diary(db_session, await make_user(db_session))
    stranger = await make_user(db_session)
    r = await client.post(f"/v1/diaries/{diary.id}/drafts/seen", headers=_auth(stranger))
    assert r.status_code == 404


async def test_a_typed_entry_records_who_made_it(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    r = await client.post(
        f"/v1/diaries/{diary.id}/entries",
        json={"entry_date": "2026-12-01", "title": "Park"},
        headers=_auth(owner),
    )
    assert r.status_code == 201, r.text
    entry = (
        await db_session.execute(select(Entry).where(Entry.id == uuid.UUID(r.json()["id"])))
    ).scalar_one()
    assert entry.created_by_user_id == owner.id


# A rewrite someone asked for (Regenerate) is new for everyone else, not for them.
async def test_rewrite_i_asked_for_is_new_only_for_others(
    client: AsyncClient, db_session: AsyncSession
):
    owner, editor, diary = await _family_diary_with_editor(db_session)
    looked = datetime.now(UTC) - timedelta(hours=1)
    await _seen(db_session, owner, diary, looked)
    await _seen(db_session, editor, diary, looked)
    e = await make_entry(db_session, diary)
    e.ai_requested_by_user_id = owner.id
    await db_session.commit()
    await _success(db_session, e, looked + timedelta(minutes=5))
    assert await _new(client, diary, owner) == 0
    assert await _new(client, diary, editor) == 1


async def test_regenerate_records_who_asked(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    e = await make_entry(db_session, await make_diary(db_session, owner))
    entry_id, owner_id = e.id, owner.id
    with patch("app.workers.tasks.generate_entry_draft"):
        r = await client.post(f"/v1/entries/{entry_id}/regenerate", headers=_auth(owner))
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert (await db_session.get(Entry, entry_id)).ai_requested_by_user_id == owner_id


async def test_an_automatic_draft_clears_who_asked(client: AsyncClient, db_session: AsyncSession):
    from app.workers.tasks import enqueue_entry_draft

    owner = await make_user(db_session)
    e = await make_entry(db_session, await make_diary(db_session, owner))
    e.ai_requested_by_user_id = owner.id
    await db_session.commit()
    entry_id = e.id
    with patch("app.workers.tasks.generate_entry_draft"):
        await enqueue_entry_draft(entry_id)
    db_session.expire_all()
    assert (await db_session.get(Entry, entry_id)).ai_requested_by_user_id is None
