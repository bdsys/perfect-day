"""Row 122: reactions and comments go with the entry, the diary or the writer's account,
and stay when a diary is handed over."""

from __future__ import annotations

import pytest
from sqlalchemy import delete, func, select

from app.models import CommentReaction, Diary, Entry, EntryComment, EntryReaction
from tests.fixtures.factories import mark_due_for_hard_delete
from tests.integration.talk_helpers import ago, comment, make_family, react, react_to


async def _writers(db, model) -> set:
    return set((await db.scalars(select(model.user_id))).all())


@pytest.mark.parametrize("gone", ["entry", "diary"])
async def test_nothing_is_left_behind(client, db_session, gone):
    from app.workers.hard_delete import hard_delete_diary

    f = await make_family(db_session)
    await comment(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.mary)
    if gone == "entry":
        await db_session.execute(delete(Entry).where(Entry.id == f.entry.id))
        await db_session.commit()
    else:
        f.diary.deleted_at = ago(days=31)
        f.diary.hard_delete_after = ago(days=1)
        await db_session.commit()
        await hard_delete_diary(f.diary.id)

    assert await db_session.scalar(select(func.count()).select_from(EntryComment)) == 0
    assert await db_session.scalar(select(func.count()).select_from(EntryReaction)) == 0


async def test_a_deleted_account_takes_only_its_own(client, db_session):
    from app.workers.hard_delete import hard_delete_user

    f = await make_family(db_session)
    mary_id, owner_id = f.mary.id, f.owner.id
    for who in (f.mary, f.owner):
        await comment(db_session, f.entry, who)
        await react(db_session, f.entry, who)
    await mark_due_for_hard_delete(db_session, f.mary)
    await hard_delete_user(mary_id)

    assert await _writers(db_session, EntryComment) == {owner_id}
    assert await _writers(db_session, EntryReaction) == {owner_id}


async def test_a_handover_keeps_everyone_elses(client, db_session):
    from app.workers.hard_delete import hard_delete_user

    f = await make_family(db_session)
    owner_id, mary_id, ana_id, diary_id = f.owner.id, f.mary.id, f.ana.id, f.diary.id
    for who in (f.owner, f.mary, f.ana):
        await comment(db_session, f.entry, who)
        await react(db_session, f.entry, who)
    f.diary.handover_to_user_id = mary_id
    await mark_due_for_hard_delete(db_session, f.owner)
    await hard_delete_user(owner_id)

    new_owner = await db_session.scalar(select(Diary.owner_user_id).where(Diary.id == diary_id))
    assert new_owner == mary_id
    assert await _writers(db_session, EntryComment) == {mary_id, ana_id}
    assert await _writers(db_session, EntryReaction) == {mary_id, ana_id}


async def test_replies_go_with_the_comment_and_with_its_writers_account(client, db_session):
    """Also what others wrote and reacted under it; what stands beside it stays."""
    from app.workers.hard_delete import hard_delete_user

    f = await make_family(db_session)
    mary_id = f.mary.id
    marys = await comment(db_session, f.entry, f.mary)
    under = await comment(db_session, f.entry, f.ana, to=marys)
    beside = await comment(db_session, f.entry, f.ana)
    answer = await comment(db_session, f.entry, f.owner, to=beside)
    for said, who in ((marys, f.ana), (under, f.owner), (beside, f.mary), (beside, f.owner)):
        await react_to(db_session, said, who)
    kept = {beside.id, answer.id}
    owner_id = f.owner.id
    await mark_due_for_hard_delete(db_session, f.mary)
    await hard_delete_user(mary_id)

    db_session.expire_all()
    assert set(await db_session.scalars(select(EntryComment.id))) == kept
    assert await _writers(db_session, CommentReaction) == {owner_id}
