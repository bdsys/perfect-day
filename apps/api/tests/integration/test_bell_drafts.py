"""Row 128: "3 new drafts to look at in Nora's Diary", one line per diary in the bell.

The rule for "new" is row 100's (`app.services.new_drafts`), so most tests also compare the
line with the number the diary's page shows ("Draft (3)")."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, update

from app.models import DiaryDraftView, DiaryPermission, Entry, LLMGeneration, User
from app.services.ai_draft_jobs import add_job, finish_job, mark_started
from app.services.sharing import effective_role, may_edit_diary
from app.services.tier import PLAN_LIMITS
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete
from tests.integration.talk_helpers import ago, auth, comment, make_family, share


@pytest.fixture
async def f(client, db_session) -> SimpleNamespace:
    """Sam owns Nora's Diary (on Family); Ed edits it, Mary and Ana view it, Eve is not in it."""
    family = await make_family(db_session)
    family.ed = await make_user(db_session, display_name="Ed")
    await share(db_session, family.diary, family.ed, role="editor")
    return family


async def _written(db, entry: Entry, at: datetime | None = None, status: str = "success") -> None:
    db.add(
        LLMGeneration(
            entry_id=entry.id,
            model="m",
            prompt_hash="h",
            status=status,
            mode="events",
            created_at=at or datetime.now(UTC),
        )
    )
    await db.commit()


async def ai_draft(db, diary, at: datetime | None = None, title: str = "SECRETTITLE") -> Entry:
    entry = await make_entry(db, diary, title=title, body_markdown="SECRETBODY")
    await _written(db, entry, at)
    return entry


async def _bell(client, who) -> list[dict]:
    r = await client.get("/v1/bell", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["notices"]


async def _badge(client, who) -> int:
    return (await client.get("/v1/feed/summary", headers=auth(who))).json()["new_notices"]


async def _on_the_page(client, diary, who) -> int:
    """The number in "Draft (3)" on the diary's page."""
    r = await client.get(f"/v1/diaries/{diary.id}/entries/ai-status", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["new_drafts"]


async def _look_at_drafts(client, diary, who) -> None:
    r = await client.post(f"/v1/diaries/{diary.id}/drafts/seen", headers=auth(who))
    assert r.status_code == 204, r.text


async def _open_bell(client, who) -> None:
    as_of = (await client.get("/v1/bell", headers=auth(who))).json()["as_of"]
    r = await client.post("/v1/bell/seen", json={"up_to": as_of}, headers=auth(who))
    assert r.status_code == 204


async def test_a_new_draft_tells_the_owner_and_an_editor_never_a_viewer(client, db_session, f):
    at = ago(minutes=5)
    await ai_draft(db_session, f.diary, at)
    line = {
        "kind": "drafts",
        "diary_id": str(f.diary.id),
        "diary_name": "Nora's Diary",
        "entry_id": None,
        "entry_title": None,
        "drafts": 1,
        "special_day": None,
        "photos": 0,
        "shares_at": None,
        "people": 0,
        "entries": 0,
        "can_come_back": False,
        "page_title": None,
        "page_path": None,
        "comment_id": None,
        "names": [],
        "reactions": [],
        "is_new": True,
    }
    for who in (f.owner, f.ed):
        [notice] = await _bell(client, who)
        assert datetime.fromisoformat(notice.pop("at")) == at
        assert notice == line
        assert await _badge(client, who) == 1
    for who in (f.mary, f.ana, f.eve):
        assert await _bell(client, who) == []
        assert await _badge(client, who) == 0


async def test_one_line_per_diary_with_the_number_on_its_page(client, db_session, f):
    newest = ago(minutes=1)
    await ai_draft(db_session, f.diary, ago(hours=3))
    await ai_draft(db_session, f.diary, newest)
    await ai_draft(db_session, f.diary, ago(hours=2))
    other = await make_diary(db_session, f.owner, name="Leo's Diary")
    await ai_draft(db_session, other, ago(minutes=30))
    await comment(db_session, f.entry, f.mary, at=ago(minutes=10))

    notices = await _bell(client, f.owner)
    assert [(n["kind"], n["diary_name"], n["drafts"]) for n in notices] == [
        ("drafts", "Nora's Diary", 3),
        ("comment", "Nora's Diary", 0),
        ("drafts", "Leo's Diary", 1),
    ]
    assert datetime.fromisoformat(notices[0]["at"]) == newest
    assert await _badge(client, f.owner) == 3  # lines, not drafts
    assert await _on_the_page(client, f.diary, f.owner) == 3
    assert await _on_the_page(client, other, f.owner) == 1


async def test_a_draft_someone_else_typed_counts_and_your_own_does_not(client, db_session, f):
    typed = await make_entry(db_session, f.diary)
    typed.created_by_user_id = f.ed.id
    await db_session.commit()
    [notice] = await _bell(client, f.owner)
    assert notice["drafts"] == 1
    assert await _bell(client, f.ed) == []
    # The AI polishing it is not news to the one who typed it either.
    await _written(db_session, typed)
    assert await _bell(client, f.ed) == []
    assert await _badge(client, f.ed) == 0


async def test_a_rewrite_you_asked_for_is_not_news_to_you(client, db_session, f):
    draft = await ai_draft(db_session, f.diary)
    draft.ai_requested_by_user_id = f.owner.id
    await db_session.commit()
    assert await _bell(client, f.owner) == []
    assert len(await _bell(client, f.ed)) == 1


async def test_what_is_not_a_finished_new_draft_makes_no_line(client, db_session, f):
    now = datetime.now(UTC)
    failed = await make_entry(db_session, f.diary)
    await _written(db_session, failed, status="failed")
    await make_entry(db_session, f.diary)  # typed before anyone's name was kept
    published = await ai_draft(db_session, f.diary)
    published.status, published.published_at = "published", now
    trashed = await ai_draft(db_session, f.diary)
    trashed.deleted_at = now
    await db_session.commit()
    assert await _bell(client, f.owner) == []
    assert await _badge(client, f.owner) == 0

    # Still being written, then done.
    draft = await ai_draft(db_session, f.diary)
    job = await add_job(db_session, draft.id)
    await mark_started(db_session, job, draft.id)
    await db_session.commit()
    assert await _bell(client, f.owner) == []
    await finish_job(db_session, job)
    await db_session.commit()
    assert len(await _bell(client, f.owner)) == 1


async def test_opening_the_draft_list_clears_the_line_for_that_person(client, db_session, f):
    await ai_draft(db_session, f.diary, ago(minutes=5))
    other = await make_diary(db_session, f.owner, name="Leo's Diary")
    await ai_draft(db_session, other, ago(minutes=4))

    await _look_at_drafts(client, f.diary, f.owner)
    assert [n["diary_name"] for n in await _bell(client, f.owner)] == ["Leo's Diary"]
    assert await _badge(client, f.owner) == 1
    assert len(await _bell(client, f.ed)) == 1  # he hasn't looked

    await ai_draft(db_session, f.diary)
    notices = await _bell(client, f.owner)
    assert [(n["diary_name"], n["drafts"]) for n in notices] == [
        ("Nora's Diary", 1),
        ("Leo's Diary", 1),
    ]


async def test_opening_the_bell_clears_the_number_and_keeps_the_line(client, db_session, f):
    await ai_draft(db_session, f.diary, ago(minutes=5))
    await _open_bell(client, f.owner)
    assert await _badge(client, f.owner) == 0
    [notice] = await _bell(client, f.owner)
    assert (notice["drafts"], notice["is_new"]) == (1, False)
    assert await _on_the_page(client, f.diary, f.owner) == 1

    await ai_draft(db_session, f.diary)
    assert await _badge(client, f.owner) == 1
    [notice] = await _bell(client, f.owner)
    assert (notice["drafts"], notice["is_new"]) == (2, True)


async def test_publishing_and_deleting_lower_the_number(client, db_session, f):
    first = await ai_draft(db_session, f.diary, ago(minutes=5))
    second = await ai_draft(db_session, f.diary, ago(minutes=4))
    r = await client.post(f"/v1/entries/{first.id}/publish", headers=auth(f.owner))
    assert r.status_code == 200, r.text
    assert [n["drafts"] for n in await _bell(client, f.owner)] == [1]
    r = await client.delete(f"/v1/entries/{second.id}", headers=auth(f.owner))
    assert r.status_code == 204, r.text
    assert await _bell(client, f.owner) == []


async def test_losing_the_edit_right_takes_the_line_away(client, db_session, f):
    await ai_draft(db_session, f.diary)
    assert len(await _bell(client, f.ed)) == 1

    # The owner leaves Family: an editor acts as a viewer.
    for tier in ("plus", "free"):
        await db_session.execute(
            update(User).where(User.id == f.owner.id).values(subscription_tier=tier)
        )
        await db_session.commit()
        assert await _bell(client, f.ed) == []
        assert await _badge(client, f.ed) == 0
        assert len(await _bell(client, f.owner)) == 1
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="family")
    )
    await db_session.commit()
    assert len(await _bell(client, f.ed)) == 1

    # Changed to "Can view", then removed.
    ed_in_it = DiaryPermission.user_id == f.ed.id
    await db_session.execute(update(DiaryPermission).where(ed_in_it).values(role="viewer"))
    await db_session.commit()
    assert await _bell(client, f.ed) == []
    assert await _badge(client, f.ed) == 0
    await db_session.execute(delete(DiaryPermission).where(ed_in_it))
    await db_session.commit()
    assert await _bell(client, f.ed) == []
    assert await _badge(client, f.ed) == 0


async def test_the_sql_rule_is_effective_role(client, db_session, f):
    """`may_edit_diary` and `effective_role` are one rule in two languages."""
    for tier in PLAN_LIMITS:
        for role in ("viewer", "editor"):
            await db_session.execute(
                update(User).where(User.id == f.owner.id).values(subscription_tier=tier)
            )
            await db_session.execute(
                update(DiaryPermission).where(DiaryPermission.user_id == f.ed.id).values(role=role)
            )
            await db_session.commit()
            from app.models import Diary

            may = await db_session.scalar(select(Diary.id).where(may_edit_diary(f.ed.id)))
            assert (may is not None) == (effective_role(role, tier) == "editor"), (tier, role)


async def test_a_deleted_diary_leaves_the_bell(client, db_session, f):
    await ai_draft(db_session, f.diary)
    r = await client.delete(f"/v1/diaries/{f.diary.id}", headers=auth(f.owner))
    assert r.status_code in (200, 204), r.text
    for who in (f.owner, f.ed):
        assert await _bell(client, who) == []
        assert await _badge(client, who) == 0


async def test_thirty_days_by_the_newest_draft(client, db_session, f):
    await ai_draft(db_session, f.diary, ago(days=40))
    assert await _bell(client, f.owner) == []
    assert await _badge(client, f.owner) == 0
    # A new one brings the line back, and it says what the page says: both are unseen.
    await ai_draft(db_session, f.diary)
    [notice] = await _bell(client, f.owner)
    assert notice["drafts"] == 2 == await _on_the_page(client, f.diary, f.owner)


async def test_the_switch_stops_only_these_lines(client, db_session, f):
    await ai_draft(db_session, f.diary)
    await comment(db_session, f.entry, f.mary)
    r = await client.patch("/v1/auth/me", json={"notify_diary": False}, headers=auth(f.owner))
    assert r.status_code == 200, r.text
    assert [n["kind"] for n in await _bell(client, f.owner)] == ["comment"]
    assert await _badge(client, f.owner) == 1
    assert await _on_the_page(client, f.diary, f.owner) == 1  # the page still says so
    assert len(await _bell(client, f.ed)) == 1  # his own switch is on

    off = {"notify_diary": True, "notify_comments": False}
    await client.patch("/v1/auth/me", json=off, headers=auth(f.owner))
    assert [n["kind"] for n in await _bell(client, f.owner)] == ["drafts"]


async def test_the_bell_says_nothing_of_what_a_draft_holds(client, db_session, f):
    await ai_draft(db_session, f.diary)
    r = await client.get("/v1/bell", headers=auth(f.ed))
    assert len(r.json()["notices"]) == 1
    assert "SECRET" not in r.text and "@" not in r.text


async def test_deleting_an_account_leaves_the_others_theirs(client, db_session, f):
    from app.workers.hard_delete import hard_delete_user

    draft = await make_entry(db_session, f.diary)
    draft.created_by_user_id = f.ed.id
    await db_session.commit()
    ed_id: uuid.UUID = f.ed.id
    await _look_at_drafts(client, f.diary, f.ed)
    assert len(await _bell(client, f.owner)) == 1
    await mark_due_for_hard_delete(db_session, f.ed)
    await hard_delete_user(ed_id)
    left = await db_session.scalars(select(DiaryDraftView).where(DiaryDraftView.user_id == ed_id))
    assert left.all() == []
    assert (await client.get("/v1/bell", headers=auth(f.owner))).status_code == 200


async def test_seen_moves_with_a_late_ai_rewrite(client, db_session, f):
    """Seen, then the calendar changed and the app had the AI write it again: new again."""
    draft = await ai_draft(db_session, f.diary, ago(hours=2))
    await _look_at_drafts(client, f.diary, f.owner)
    assert await _bell(client, f.owner) == []
    await _written(db_session, draft, datetime.now(UTC) + timedelta(seconds=1))
    [notice] = await _bell(client, f.owner)
    assert notice["drafts"] == 1
