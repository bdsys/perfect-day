"""Row 169: what a rule says about sharing the entries it makes."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.models import AutoCreationRule, DiaryPermission
from app.workers.handover import give_diary
from tests.fixtures.factories import make_diary, make_user
from tests.integration.talk_helpers import auth

CONDITION = {"op": "AND", "children": [{"field": "title", "op": "contains", "value": "swim"}]}


@pytest.fixture
async def owner(client, db_session):
    return await make_user(db_session)


@pytest.fixture
async def diary(db_session, owner):
    return await make_diary(db_session, owner)


async def _new(client, diary, who, **more) -> dict:
    r = await client.post(
        f"/v1/diaries/{diary.id}/rules",
        json={"name": "Swim", "condition": CONDITION, **more},
        headers=auth(who),
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _patch(client, rule, who, body, status=200) -> dict:
    r = await client.patch(f"/v1/rules/{rule['id']}", json=body, headers=auth(who))
    assert r.status_code == status, r.text
    return r.json()


async def _stored(db, rule) -> dict:
    row = await db.get(AutoCreationRule, rule["id"], populate_existing=True)
    return row.options


async def test_a_new_rule_asks(client, diary, owner):
    rule = await _new(client, diary, owner)
    assert rule["sharing"] == "ask"
    listed = await client.get(f"/v1/diaries/{diary.id}/rules", headers=auth(owner))
    assert listed.json()[0]["sharing"] == "ask"


async def test_a_rule_can_be_made_automatic_from_the_start(client, db_session, diary, owner):
    rule = await _new(client, diary, owner, sharing="auto")
    assert rule["sharing"] == "auto"
    assert datetime.fromisoformat((await _stored(db_session, rule))["sharing_since"]).tzinfo


async def test_automatic_is_kept_with_its_time_and_not_shown_among_the_options(
    client, db_session, diary, owner
):
    rule = await _new(client, diary, owner)
    changed = await _patch(client, rule, owner, {"sharing": "auto"})
    assert changed["sharing"] == "auto"
    assert changed["options"] == {"recurring": "per_instance", "multi_day": "per_day"}
    first = (await _stored(db_session, rule))["sharing_since"]

    # A page from before this release sends the options back without it.
    old_page = {"name": "Swimming", "options": {"recurring": "per_series"}}
    assert (await _patch(client, rule, owner, old_page))["sharing"] == "auto"
    await _patch(client, rule, owner, {"sharing": "auto"})
    stored = await _stored(db_session, rule)
    assert stored["sharing_since"] == first
    assert stored["recurring"] == "per_series"


async def test_turning_it_off_and_on_starts_afresh(client, db_session, diary, owner):
    rule = await _new(client, diary, owner, sharing="auto")
    first = (await _stored(db_session, rule))["sharing_since"]
    assert (await _patch(client, rule, owner, {"sharing": "ask"}))["sharing"] == "ask"
    assert "sharing_since" not in await _stored(db_session, rule)
    await _patch(client, rule, owner, {"sharing": "auto"})
    assert (await _stored(db_session, rule))["sharing_since"] > first


async def test_another_word_is_refused(client, diary, owner):
    rule = await _new(client, diary, owner)
    await _patch(client, rule, owner, {"sharing": "always"}, status=422)


async def test_an_editor_cannot_change_it(client, db_session, diary, owner):
    editor = await make_user(db_session)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=editor.id, role="editor"))
    await db_session.commit()
    rule = await _new(client, diary, owner)
    await _patch(client, rule, editor, {"sharing": "auto"}, status=403)


async def test_a_new_owner_never_chose_automatic(client, db_session, diary, owner):
    auto = await _new(client, diary, owner, sharing="auto")
    draft = await _new(client, diary, owner, sharing="draft")
    heir = await make_user(db_session)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=heir.id, role="editor"))
    await db_session.commit()
    await db_session.refresh(diary)
    await give_diary(db_session, diary, heir.id)
    await db_session.commit()
    listed = await client.get(f"/v1/diaries/{diary.id}/rules", headers=auth(heir))
    assert {r["id"]: r["sharing"] for r in listed.json()} == {
        auto["id"]: "ask",
        draft["id"]: "draft",
    }
