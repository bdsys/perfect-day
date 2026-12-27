"""Accepting again when the terms change (tracker row 133): what the API refuses until an
account does, what stays open, what is stored, and when the AI waits.

The borders between accounts are in tests/unit/test_agreement.py, and the list of every
route in tests/unit/test_agreement_routes.py.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import agreement
from app.core.agreement import CHANGES, Change
from app.core.ai_agreement import AI_TERMS_VERSION
from app.models import AgreementAcceptance, Diary, User
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_event,
    make_user,
    mark_due_for_hard_delete,
)
from tests.integration.talk_helpers import auth, share
from tests.integration.test_ai_drafts import _owner_with_entry, _provider, _run_draft
from tests.unit.test_agreement_routes import BLOCKED, OPEN, _lines

AGREE = "/v1/auth/ai-agreement"
ME = "/v1/auth/me"
DIARIES = "/v1/diaries"
JOINED = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
ENQUEUE = "app.workers.tasks.enqueue_entry_draft"


async def _early(db: AsyncSession, **kw) -> User:
    """An account from before the terms: it agreed to the AI only."""
    user = await make_user(db, **kw)
    user.ai_agreed_at = JOINED
    user.ai_agreement_version = "2026-12-16"
    await db.commit()
    return user


async def _stored(db: AsyncSession, user: User) -> tuple[User, list[tuple]]:
    fresh = (
        await db.execute(
            select(User).where(User.id == user.id).execution_options(populate_existing=True)
        )
    ).scalar_one()
    rows = await db.execute(
        select(AgreementAcceptance)
        .where(AgreementAcceptance.user_id == user.id)
        .order_by(AgreementAcceptance.accepted_at)
    )
    return fresh, [(a.change_version, a.terms_version, a.accepted_at) for a in rows.scalars()]


def _code(r) -> str | None:
    return (r.json().get("error") or {}).get("code") if r.content else None


@pytest.fixture
def changes(monkeypatch):
    """Later changes, numbered from 2: for each, whether it is about the AI."""

    def use(*about_ai: bool) -> None:
        later = [Change(i, f"Change {i}.", ai) for i, ai in enumerate(about_ai, start=2)]
        monkeypatch.setattr(agreement, "CHANGES", (CHANGES[0], *later))

    return use


async def test_an_early_account_is_asked_once(client: AsyncClient, db_session: AsyncSession):
    user = await _early(db_session)
    me = (await client.get(ME, headers=auth(user))).json()
    assert me["agreement_needed"] is True
    assert me["agreement_version"] == 1
    assert me["agreement_changes"] == [CHANGES[0].text]

    refused = await client.get(DIARIES, headers=auth(user))
    assert refused.status_code == 403
    error = refused.json()["error"]
    assert error["code"] == "agreement_required"
    assert "Reload this page" in error["message"]
    assert error["details"] == {"version": 1, "changes": [CHANGES[0].text]}

    agreed = await client.post(AGREE, json={"version": 1}, headers=auth(user))
    assert agreed.status_code == 200, agreed.text
    assert agreed.json()["agreement_needed"] is False
    assert agreed.json()["agreement_changes"] == []
    # The same token, on any device.
    assert (await client.get(DIARIES, headers=auth(user))).status_code == 200

    stored, kept = await _stored(db_session, user)
    assert stored.agreed_change == 1
    # The AI has been allowed since the first agreement, and nothing waited for this one.
    assert (stored.ai_agreed_at, stored.ai_agreement_version) == (JOINED, "2026-12-16")
    assert kept[0] == (0, "2026-12-16", JOINED)
    assert [k[:2] for k in kept[1:]] == [(1, AI_TERMS_VERSION)]
    assert datetime.now(UTC) - kept[1][2] < timedelta(minutes=1)

    # A second tab, or a double click.
    again = await client.post(AGREE, json={"version": 1}, headers=auth(user))
    assert again.status_code == 200
    assert (await _stored(db_session, user))[1] == kept


async def test_two_presses_at_once_keep_one(client: AsyncClient, db_session: AsyncSession):
    user = await _early(db_session)
    answers = await asyncio.gather(
        *(client.post(AGREE, json={"version": 1}, headers=auth(user)) for _ in range(3))
    )
    assert [r.status_code for r in answers] == [200] * 3
    assert len((await _stored(db_session, user))[1]) == 2  # the early one, and this


async def test_who_accepted_all_three_is_not_asked(client: AsyncClient, db_session: AsyncSession):
    user = await make_user(db_session)
    user.ai_agreement_version = "2026-12-23"
    await db_session.commit()
    assert user.agreed_change is None  # as every account is when this ships
    assert (await client.get(ME, headers=auth(user))).json()["agreement_needed"] is False
    assert (await client.get(DIARIES, headers=auth(user))).status_code == 200


async def test_signing_up_accepts_the_newest_and_keeps_it(
    client: AsyncClient, db_session: AsyncSession, changes
):
    changes(True, False)
    r = await client.post(
        "/v1/auth/register",
        json={"email": "new@example.com", "password": "Password1!", "ai_agreement": True},
    )
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(DIARIES, headers=headers)).status_code == 200
    user = (
        await db_session.execute(select(User).where(User.email == "new@example.com"))
    ).scalar_one()
    stored, kept = await _stored(db_session, user)
    assert stored.agreed_change == 3
    assert kept == [(3, AI_TERMS_VERSION, stored.ai_agreed_at)]


async def test_a_google_sign_up_is_refused_until_it_agrees(
    client: AsyncClient, db_session: AsyncSession
):
    """The screen always stopped it; now the API does too."""
    user = await make_user(db_session, ai_agreed=False)
    refused = await client.get(DIARIES, headers=auth(user))
    assert (refused.status_code, _code(refused)) == (403, "agreement_required")
    assert refused.json()["error"]["details"]["changes"] == []  # all of it is new to them
    # As the web app before this release sent it: no body.
    assert (await client.post(AGREE, headers=auth(user))).status_code == 200
    assert (await client.get(DIARIES, headers=auth(user))).status_code == 200
    stored, kept = await _stored(db_session, user)
    assert kept == [(1, AI_TERMS_VERSION, stored.ai_agreed_at)]


def _url(path: str) -> str:
    return re.sub(r"\{[a-z_]+\}", lambda _: str(uuid.uuid4()), path)


async def test_the_api_refuses_every_blocked_route(client: AsyncClient, db_session: AsyncSession):
    """Asked with nothing in the body: the refusal comes before anything else is read."""
    user = await _early(db_session)
    wrong = {}
    for route in sorted(_lines(BLOCKED)):
        method, path = route.split(" ")
        r = await client.request(method, _url(path), headers=auth(user))
        if (r.status_code, _code(r)) != (403, "agreement_required"):
            wrong[route] = (r.status_code, r.text[:80])
    assert wrong == {}


async def test_the_open_routes_answer(client: AsyncClient, db_session: AsyncSession):
    wrong = {}
    for route in sorted(_lines(OPEN)):
        method, path = route.split(" ")
        user = await _early(db_session)  # its own: one route deletes the account
        r = await client.request(method, _url(path), headers=auth(user))
        if r.status_code in (401, 403) or r.status_code >= 500:
            wrong[route] = (r.status_code, r.text[:80])
    assert wrong == {}


async def test_someone_who_wont_accept_can_leave_and_come_back(
    client: AsyncClient, db_session: AsyncSession
):
    user = await _early(db_session)
    assert (await client.delete("/v1/auth/account", headers=auth(user))).status_code == 200
    # Pending deletion comes first: the restore screen, not the agreement.
    r = await client.get(DIARIES, headers=auth(user))
    assert r.status_code == 403 and "account_pending_deletion" in r.text
    assert (await client.post("/v1/auth/account/restore", headers=auth(user))).status_code == 204
    r = await client.get(DIARIES, headers=auth(user))
    assert _code(r) == "agreement_required"


async def test_the_check_costs_no_query(client: AsyncClient, db_session: AsyncSession):
    import app.core.database as db_module

    user = await _early(db_session)
    headers = auth(user)
    engine = db_module.get_engine().sync_engine
    seen: list[str] = []

    def record(conn, cursor, statement, *args):
        if "FROM users" in statement or "agreement_acceptances" in statement:
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert (await client.get(DIARIES, headers=headers)).status_code == 403
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(seen) == 1  # the account itself, which every request loads


async def test_only_what_was_shown_is_accepted(
    client: AsyncClient, db_session: AsyncSession, changes
):
    user = await _early(db_session)
    changes(False)  # comes out while the screen with change 1 is open
    r = await client.post(AGREE, json={"version": 1}, headers=auth(user))
    assert r.json()["agreement_needed"] is True
    assert r.json()["agreement_changes"] == ["Change 2."]
    # A page can't accept what doesn't exist yet.
    r = await client.post(AGREE, json={"version": 99}, headers=auth(user))
    assert r.json()["agreement_needed"] is False
    stored, kept = await _stored(db_session, user)
    assert stored.agreed_change == 2
    assert [k[0] for k in kept] == [0, 1, 2]
    for bad in (0, -1, "x", None):
        r = await client.post(AGREE, json={"version": bad}, headers=auth(user))
        assert r.status_code == 422, bad


async def test_whoever_missed_several_accepts_them_together(
    client: AsyncClient, db_session: AsyncSession, changes
):
    changes(False, False)
    user = await _early(db_session)
    me = (await client.get(ME, headers=auth(user))).json()
    assert me["agreement_changes"] == [CHANGES[0].text, "Change 2.", "Change 3."]
    r = await client.post(AGREE, json={"version": me["agreement_version"]}, headers=auth(user))
    assert r.json()["agreement_needed"] is False


async def test_drafts_carry_on_until_the_owner_accepts(db_url: str, db_session: AsyncSession):
    owner, entry = await _owner_with_entry(db_session)
    owner.ai_agreed_at, owner.ai_agreement_version = JOINED, "2026-12-16"
    await db_session.commit()
    anthropic = _provider()
    await _run_draft(db_url, entry.id, anthropic)
    assert anthropic.generate.await_count == 1


async def test_a_change_about_the_ai_stops_drafts_until_the_owner_accepts(
    client: AsyncClient, db_url: str, db_session: AsyncSession, changes
):
    """The owner's acceptance counts, whoever else is in the diary (row 112)."""
    changes(True)
    owner, entry = await _owner_with_entry(db_session, tier="family")  # Free has no editors
    editor = await make_user(db_session)
    editor.agreed_change = 2
    await db_session.commit()
    diary = await db_session.get(Diary, entry.diary_id)
    assert diary is not None
    await share(db_session, diary, editor, role="editor")

    anthropic = _provider()
    await _run_draft(db_url, entry.id, anthropic)
    anthropic.generate.assert_not_called()
    with patch(ENQUEUE, AsyncMock()) as queued:
        r = await client.post(f"/v1/entries/{entry.id}/regenerate", headers=auth(editor))
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "ai_agreement_required"
        queued.assert_not_awaited()

        before = (await _stored(db_session, owner))[0].ai_agreed_at
        r = await client.post(AGREE, json={"version": 2}, headers=auth(owner))
        assert r.status_code == 200, r.text
        # What was skipped meanwhile is drafted now.
        assert [c.args[0] for c in queued.await_args_list] == [entry.id]
    stored, _ = await _stored(db_session, owner)
    assert stored.ai_agreed_at > before
    assert stored.ai_agreement_version == AI_TERMS_VERSION
    await _run_draft(db_url, entry.id, anthropic)
    assert anthropic.generate.await_count == 1


async def test_accepting_an_ordinary_change_queues_no_drafts(
    client: AsyncClient, db_session: AsyncSession
):
    """An old entry that never got a draft must not get one because the terms changed."""
    owner = await _early(db_session)
    entry = await make_entry(
        db_session, await make_diary(db_session, owner), title=None, body_markdown=None
    )
    await make_event(db_session, entry=entry, payload={"summary": "Swim"})
    with patch(ENQUEUE, AsyncMock()) as queued:
        await client.post(AGREE, json={"version": 1}, headers=auth(owner))
        queued.assert_not_awaited()


async def test_a_diary_goes_on_for_the_others(client: AsyncClient, db_session: AsyncSession):
    """Each person answers for themselves: a waiting owner doesn't shut the family out."""
    owner = await _early(db_session)
    diary = await make_diary(db_session, owner)
    viewer = await make_user(db_session)
    waiting = await _early(db_session)
    await share(db_session, diary, viewer)
    await share(db_session, diary, waiting)
    url = f"/v1/diaries/{diary.id}"
    assert (await client.get(url, headers=auth(viewer))).status_code == 200
    assert _code(await client.get(url, headers=auth(waiting))) == "agreement_required"
    assert _code(await client.get(url, headers=auth(owner))) == "agreement_required"


async def test_the_record_goes_with_the_account(client: AsyncClient, db_session: AsyncSession):
    from app.workers.hard_delete import hard_delete_user

    user = await _early(db_session)
    await client.post(AGREE, json={"version": 1}, headers=auth(user))
    assert len((await _stored(db_session, user))[1]) == 2
    await mark_due_for_hard_delete(db_session, user)
    await hard_delete_user(user.id)
    left = await db_session.execute(
        select(AgreementAcceptance).where(AgreementAcceptance.user_id == user.id)
    )
    assert left.first() is None
