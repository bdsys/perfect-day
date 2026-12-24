"""Row 100: each person's "last opened the Draft list" time goes with the diary or the account,
and an entry a deleted person made in someone else's diary forgets who made it."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from app.models import Diary, DiaryDraftView, DiaryPermission, Entry
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete


async def test_hard_delete_diary_removes_seen_times(client, db_session):
    from app.workers.hard_delete import hard_delete_diary

    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryDraftView(user_id=owner.id, diary_id=diary.id, seen_at=datetime.now(UTC)))
    await db_session.commit()
    diary_id = diary.id

    await hard_delete_diary(diary_id, even_if_not_due=True)

    db_session.expire_all()
    rows = (
        await db_session.execute(select(DiaryDraftView).where(DiaryDraftView.diary_id == diary_id))
    ).all()
    assert rows == []
    assert (await db_session.get(Diary, diary_id)) is None


async def test_hard_delete_user_removes_their_seen_times_and_authorship(
    client, db_session, s3_client, photos_bucket
):
    from app.workers.hard_delete import hard_delete_user

    owner = await make_user(db_session, subscription_tier="family")
    editor = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=editor.id, role="editor"))
    db_session.add(DiaryDraftView(user_id=editor.id, diary_id=diary.id, seen_at=datetime.now(UTC)))
    db_session.add(DiaryDraftView(user_id=owner.id, diary_id=diary.id, seen_at=datetime.now(UTC)))
    typed = await make_entry(db_session, diary)
    typed.created_by_user_id = editor.id
    await db_session.commit()
    editor_id, owner_id, entry_id = editor.id, owner.id, typed.id
    await mark_due_for_hard_delete(db_session, editor)

    await hard_delete_user(editor_id)

    db_session.expire_all()
    left = (await db_session.execute(select(DiaryDraftView.user_id))).scalars().all()
    assert left == [owner_id]
    entry = await db_session.get(Entry, entry_id)
    assert entry is not None  # the diary keeps the entry
    assert entry.created_by_user_id is None
