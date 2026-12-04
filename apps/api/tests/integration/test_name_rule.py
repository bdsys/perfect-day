"""The rule a diary with a name starts with, and how it follows the name."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import AutoCreationRule, Diary
from app.routers.v1.rules import clean_condition
from app.services.name_rule import sync_name_rule
from tests.integration.sharing_helpers import register

OPTIONS = {"recurring": "per_instance", "multi_day": "per_day"}
MINE = {"op": "AND", "children": [{"field": "title", "op": "contains", "value": "soccer"}]}
QUEUE = "app.workers.tasks.run_name_rule_task.delay"


def name_condition(word: str) -> dict:
    return {
        "op": "OR",
        "children": [
            {"field": "title", "op": "contains_word", "value": word},
            {"field": "description", "op": "contains_word", "value": word},
        ],
    }


async def _create(client, auth, subject_name=None, relation="child", **extra) -> dict:
    body = {
        "name": "D",
        "timezone": "UTC",
        "subject_name": subject_name,
        "subject_relation": relation,
        **extra,
    }
    r = await client.post("/v1/diaries", json=body, headers=auth)
    assert r.status_code == 201, r.text
    return r.json()


async def _rename(client, auth, diary, **changes) -> None:
    r = await client.patch(f"/v1/diaries/{diary['id']}", json=changes, headers=auth)
    assert r.status_code == 200, r.text


async def _rules(client, auth, diary) -> list[dict]:
    r = await client.get(f"/v1/diaries/{diary['id']}/rules", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


async def _only_rule(client, auth, diary) -> dict:
    rules = await _rules(client, auth, diary)
    assert len(rules) == 1
    return rules[0]


async def _patch_rule(client, auth, rule, **changes) -> dict:
    r = await client.patch(f"/v1/rules/{rule['id']}", json=changes, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


async def _made_at(db_session, diary):
    return (
        await db_session.execute(
            select(Diary.name_rule_made_at).where(Diary.id == uuid.UUID(diary["id"]))
        )
    ).scalar_one()


async def _set_diary(db_session, diary, **values) -> None:
    """Change the diary without the API, so its name rule is not touched."""
    await db_session.execute(
        update(Diary).where(Diary.id == uuid.UUID(diary["id"])).values(**values)
    )
    await db_session.commit()


@pytest.fixture
async def auth(client):
    return await register(client, f"name-rule-{uuid.uuid4().hex[:8]}@example.com")


class TestMaking:
    async def test_create_with_a_name_makes_the_rule(self, client, db_session, auth):
        diary = await _create(client, auth, "Emma Rose")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention Emma"
        assert rule["condition"] == name_condition("Emma")
        assert rule["options"] == OPTIONS
        assert rule["enabled"] is True
        assert rule["source"] == "auto_name"
        assert rule["conditions_edited"] is False
        assert await _made_at(db_session, diary) is not None

    @pytest.mark.parametrize("extra", [{}, {"name_rule_enabled": True}])
    async def test_create_makes_it_on(self, client, auth, extra):
        diary = await _create(client, auth, "Emma", **extra)
        assert (await _only_rule(client, auth, diary))["enabled"] is True

    async def test_create_with_the_switch_off_makes_it_off(self, client, db_session, auth):
        diary = await _create(client, auth, "Emma", name_rule_enabled=False)
        rule = await _only_rule(client, auth, diary)
        assert rule["enabled"] is False
        assert rule["name"] == "Events that mention Emma"
        assert rule["condition"] == name_condition("Emma")
        assert rule["source"] == "auto_name"
        assert await _made_at(db_session, diary) is not None

    async def test_made_off_it_follows_the_name_and_stays_off(self, client, auth):
        diary = await _create(client, auth, "Emma", name_rule_enabled=False)
        with patch(QUEUE) as queued:
            await _rename(client, auth, diary, subject_name="Mia")
        rule = await _only_rule(client, auth, diary)
        assert rule["enabled"] is False
        assert rule["condition"] == name_condition("Mia")
        queued.assert_not_called()

    async def test_made_off_it_can_be_turned_on(self, client, auth):
        diary = await _create(client, auth, "Emma", name_rule_enabled=False)
        rule = await _only_rule(client, auth, diary)
        assert rule["enabled"] is False
        assert (await _patch_rule(client, auth, rule, enabled=True))["enabled"] is True

    @pytest.mark.parametrize("name", [None, "", "J"])
    async def test_off_without_a_usable_name_makes_none(self, client, auth, name):
        diary = await _create(client, auth, name, name_rule_enabled=False)
        assert await _rules(client, auth, diary) == []

    @pytest.mark.parametrize("bad", ["maybe", None])
    async def test_the_switch_must_be_a_boolean(self, client, auth, bad):
        body = {"name": "D", "timezone": "UTC", "name_rule_enabled": bad}
        assert (await client.post("/v1/diaries", json=body, headers=auth)).status_code == 422

    async def test_create_for_a_family_uses_the_whole_name(self, client, auth):
        diary = await _create(client, auth, "The  Lasses", "family")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention The Lasses"
        assert rule["condition"] == name_condition("The Lasses")

    @pytest.mark.parametrize("name", [None, "", "J"])
    async def test_create_without_a_usable_name_makes_none(self, client, db_session, auth, name):
        diary = await _create(client, auth, name)
        assert await _rules(client, auth, diary) == []
        assert await _made_at(db_session, diary) is None

    async def test_adding_a_name_later_makes_the_rule(self, client, db_session, auth):
        diary = await _create(client, auth)
        await _rename(client, auth, diary, subject_name="Emma")
        rule = await _only_rule(client, auth, diary)
        assert rule["condition"] == name_condition("Emma")
        assert rule["source"] == "auto_name"
        assert await _made_at(db_session, diary) is not None

    async def test_adding_a_name_to_a_diary_with_a_rule_makes_none(self, client, db_session, auth):
        diary = await _create(client, auth)
        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules",
            json={"name": "Mine", "condition": MINE, "enabled": False},
            headers=auth,
        )
        assert r.status_code == 201
        await _rename(client, auth, diary, subject_name="Emma")
        assert (await _only_rule(client, auth, diary))["name"] == "Mine"
        assert await _made_at(db_session, diary) is None

    async def test_an_always_rule_does_not_stop_the_name_rule(self, client, db_session, auth):
        diary = await _create(client, auth)
        db_session.add(
            AutoCreationRule(
                diary_id=uuid.UUID(diary["id"]),
                name="Events called Soccer",
                condition=MINE,
                options=OPTIONS,
                source="auto_learned",
            )
        )
        await db_session.commit()
        await _rename(client, auth, diary, subject_name="Emma")
        assert {r["source"] for r in await _rules(client, auth, diary)} == {
            "auto_learned",
            "auto_name",
        }

    async def test_saving_the_same_name_makes_a_missing_rule(self, client, db_session, auth):
        """The release before this one can name a diary without making the rule."""
        diary = await _create(client, auth)
        await _set_diary(db_session, diary, subject_name="Emma")
        with patch(QUEUE) as queue:
            await _rename(client, auth, diary, subject_name="Emma")
        rule = await _only_rule(client, auth, diary)
        assert rule["condition"] == name_condition("Emma")
        assert rule["source"] == "auto_name"
        assert await _made_at(db_session, diary) is not None
        queue.assert_called_once_with(diary["id"])

    @pytest.mark.parametrize("changes", [{"scan_enabled": False}, {"tone_hint": "plain"}])
    async def test_a_patch_without_the_name_makes_none(self, client, db_session, auth, changes):
        diary = await _create(client, auth)
        await _set_diary(db_session, diary, subject_name="Emma")
        with patch(QUEUE) as queue:
            await _rename(client, auth, diary, **changes)
        assert await _rules(client, auth, diary) == []
        assert await _made_at(db_session, diary) is None
        queue.assert_not_called()

    async def test_a_deleted_rule_never_comes_back(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        assert (await client.delete(f"/v1/rules/{rule['id']}", headers=auth)).status_code == 204
        await _rename(client, auth, diary, subject_name="Zoë")
        assert await _rules(client, auth, diary) == []

    async def test_two_at_once_make_one_rule(self, client, db_session, db_engine, auth):
        diary = await _create(client, auth)
        diary_id = uuid.UUID(diary["id"])
        await _set_diary(db_session, diary, subject_name="Emma")

        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        loaded = asyncio.Barrier(2)

        async def sync() -> bool:
            async with factory() as session:
                row = await session.get(Diary, diary_id)
                await loaded.wait()
                made = await sync_name_rule(session, row)
                await session.commit()
                return made

        assert sorted(await asyncio.gather(sync(), sync())) == [False, True]
        await _only_rule(client, auth, diary)


class TestFollowing:
    async def test_a_new_name_changes_the_word_and_the_title(self, client, auth):
        diary = await _create(client, auth, "Emma")
        before = await _only_rule(client, auth, diary)
        await _rename(client, auth, diary, subject_name="Zoë Kim")
        rule = await _only_rule(client, auth, diary)
        assert rule["id"] == before["id"]
        assert rule["name"] == "Events that mention Zoë"
        assert rule["condition"] == name_condition("Zoë")
        assert rule["options"] == OPTIONS
        assert rule["conditions_edited"] is False

    async def test_a_new_relation_alone_changes_the_word(self, client, auth):
        diary = await _create(client, auth, "The Lasses", "child")
        assert (await _only_rule(client, auth, diary))["condition"] == name_condition("The")
        await _rename(client, auth, diary, subject_relation="family")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention The Lasses"
        assert rule["condition"] == name_condition("The Lasses")

    async def test_a_title_the_owner_changed_stays(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        await _patch_rule(client, auth, rule, name="My girl")
        await _rename(client, auth, diary, subject_name="Zoë")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "My girl"
        assert rule["condition"] == name_condition("Zoë")

    async def test_edited_conditions_are_left_alone(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        edited = await _patch_rule(client, auth, rule, condition=name_condition("Emmy"))
        assert edited["conditions_edited"] is True
        assert edited["source"] == "auto_name"
        await _rename(client, auth, diary, subject_name="Zoë")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention Emma"
        assert rule["condition"] == name_condition("Emmy")

    async def test_conditions_edited_and_put_back_still_count_as_edited(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        await _patch_rule(client, auth, rule, condition=MINE)
        await _patch_rule(client, auth, rule, condition=name_condition("Emma"))
        await _rename(client, auth, diary, subject_name="Zoë")
        assert (await _only_rule(client, auth, diary))["condition"] == name_condition("Emma")

    async def test_saving_the_same_conditions_is_not_an_edit(self, client, auth):
        """The edit page sends the conditions every time, with case_sensitive in old tabs."""
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        same = name_condition(" Emma ")
        for leaf in same["children"]:
            leaf["case_sensitive"] = False
        saved = await _patch_rule(
            client, auth, rule, name="My girl", condition=same, options=OPTIONS
        )
        assert saved["conditions_edited"] is False
        assert saved["condition"] == name_condition("Emma")
        await _rename(client, auth, diary, subject_name="Zoë")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "My girl"
        assert rule["condition"] == name_condition("Zoë")

    async def test_a_rule_turned_off_follows_and_stays_off(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        off = await _patch_rule(client, auth, rule, enabled=False)
        assert off["conditions_edited"] is False
        await _rename(client, auth, diary, subject_name="Zoë")
        rule = await _only_rule(client, auth, diary)
        assert rule["enabled"] is False
        assert rule["condition"] == name_condition("Zoë")

    @pytest.mark.parametrize("name", [None, "", "J"])
    async def test_no_usable_name_leaves_the_rule(self, client, auth, name):
        diary = await _create(client, auth, "Emma")
        before = await _only_rule(client, auth, diary)
        await _rename(client, auth, diary, subject_name=name)
        assert await _only_rule(client, auth, diary) == before
        # A usable name again: the rule follows it from where it was.
        await _rename(client, auth, diary, subject_name="Zoë")
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention Zoë"

    async def test_saving_the_same_name_touches_nothing(self, client, db_session, auth):
        diary = await _create(client, auth, "Emma")
        before, made_at = await _only_rule(client, auth, diary), await _made_at(db_session, diary)
        with patch(QUEUE) as queue:
            await _rename(
                client,
                auth,
                diary,
                tone_hint="plain",
                subject_name="Emma",
                subject_relation="child",
            )
        assert await _only_rule(client, auth, diary) == before
        assert await _made_at(db_session, diary) == made_at
        queue.assert_not_called()

    @pytest.mark.parametrize("field", ["subject_name", "subject_relation"])
    async def test_saving_the_same_name_fixes_a_rule_left_behind(
        self, client, db_session, auth, field
    ):
        """The release before this one can rename a diary without its rule following."""
        diary = await _create(client, auth, "Emma")
        await _set_diary(db_session, diary, subject_name="Mia")
        same = {"subject_name": "Mia", "subject_relation": "child"}
        with patch(QUEUE) as queue:
            await _rename(client, auth, diary, **{field: same[field]})
        rule = await _only_rule(client, auth, diary)
        assert rule["name"] == "Events that mention Mia"
        assert rule["condition"] == name_condition("Mia")
        queue.assert_called_once_with(diary["id"])

    @pytest.mark.parametrize("changes", [{"scan_enabled": False}, {"tone_hint": "plain"}])
    async def test_a_patch_without_the_name_leaves_a_rule_behind(
        self, client, db_session, auth, changes
    ):
        diary = await _create(client, auth, "Emma")
        await _set_diary(db_session, diary, subject_name="Mia")
        before = await _only_rule(client, auth, diary)
        with patch(QUEUE) as queue:
            await _rename(client, auth, diary, **changes)
        assert await _only_rule(client, auth, diary) == before
        queue.assert_not_called()

    async def test_a_save_of_the_old_name_waits_for_a_rename(self, client, db_session, auth):
        """A second tab saves the old name, unchanged, while the rename is being saved."""
        diary = await _create(client, auth, "Emma")
        row = await db_session.get(Diary, uuid.UUID(diary["id"]))
        row.subject_name = "Mia"
        await db_session.flush()  # as a PATCH does
        assert await sync_name_rule(db_session, row) is True
        with patch(QUEUE) as queue:
            saving = asyncio.create_task(_rename(client, auth, diary, subject_name="Emma"))
            await asyncio.sleep(0.5)
            assert not saving.done()
            await db_session.commit()
            await saving
        # The name stayed "Mia" (the second save had nothing to write), so the rule does too.
        r = await client.get(f"/v1/diaries/{diary['id']}", headers=auth)
        assert r.json()["subject_name"] == "Mia"
        assert (await _only_rule(client, auth, diary))["condition"] == name_condition("Mia")
        queue.assert_not_called()

    async def test_conditions_that_are_not_the_generated_ones_are_left_alone(
        self, client, db_session, auth
    ):
        """After a rollback the previous release can save an edit without marking it."""
        diary = await _create(client, auth, "Emma")
        await db_session.execute(
            update(AutoCreationRule)
            .where(AutoCreationRule.diary_id == uuid.UUID(diary["id"]))
            .values(condition=MINE)
        )
        await db_session.commit()
        await _rename(client, auth, diary, subject_name="Zoë")
        assert (await _only_rule(client, auth, diary))["condition"] == MINE

    async def test_an_edit_saved_meanwhile_is_not_overwritten(self, client, db_session, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        row = await db_session.get(Diary, uuid.UUID(diary["id"]))
        stale = await db_session.get(AutoCreationRule, uuid.UUID(rule["id"]))  # before the edit
        await _patch_rule(client, auth, rule, condition=name_condition("Emmy"))
        row.subject_name = "Zoë"
        assert await sync_name_rule(db_session, row) is False
        await db_session.commit()
        assert stale.condition == name_condition("Emmy")
        assert (await _only_rule(client, auth, diary))["condition"] == name_condition("Emmy")

    async def test_an_edit_waits_for_the_rule_to_follow(self, client, db_session, auth):
        """The owner saves conditions while a name change is being saved: theirs win."""
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        row = await db_session.get(Diary, uuid.UUID(diary["id"]))
        row.subject_name = "Zoë"
        assert await sync_name_rule(db_session, row) is True  # holds the rule's row
        saving = asyncio.create_task(
            _patch_rule(client, auth, rule, condition=name_condition("Emma"))
        )
        await asyncio.sleep(0.5)
        assert not saving.done()
        await db_session.commit()
        saved = await saving
        assert saved["conditions_edited"] is True
        assert saved["condition"] == name_condition("Emma")

    async def test_owners_other_rules_never_follow(self, client, auth):
        diary = await _create(client, auth, "Emma")
        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules",
            json={"name": "Events that mention Emma", "condition": name_condition("Emma")},
            headers=auth,
        )
        assert r.status_code == 201
        await _rename(client, auth, diary, subject_name="Zoë")
        by_source = {rule["source"]: rule for rule in await _rules(client, auth, diary)}
        assert by_source["auto_name"]["condition"] == name_condition("Zoë")
        assert by_source["user"]["condition"] == name_condition("Emma")
        assert by_source["user"]["name"] == "Events that mention Emma"


class TestRestoring:
    """A diary in the trash when migration 0027 ran has a name, no rule and no stamp."""

    async def _trash(self, client, auth, diary) -> None:
        r = await client.delete(f"/v1/diaries/{diary['id']}", headers=auth)
        assert r.status_code == 200, r.text

    async def _restore(self, client, auth, diary):
        with patch(QUEUE) as queue:
            r = await client.post(f"/v1/diaries/{diary['id']}/restore", headers=auth)
        assert r.status_code == 200, r.text
        assert r.json()["deleted_at"] is None
        queue.assert_not_called()

    async def test_a_named_diary_without_a_rule_gets_one(self, client, db_session, auth):
        diary = await _create(client, auth)
        await self._trash(client, auth, diary)
        await _set_diary(db_session, diary, subject_name="Emma")
        await self._restore(client, auth, diary)
        rule = await _only_rule(client, auth, diary)
        assert rule["condition"] == name_condition("Emma")
        assert rule["source"] == "auto_name"
        assert await _made_at(db_session, diary) is not None

    async def test_a_rule_the_owner_deleted_stays_deleted(self, client, auth):
        diary = await _create(client, auth, "Emma")
        rule = await _only_rule(client, auth, diary)
        assert (await client.delete(f"/v1/rules/{rule['id']}", headers=auth)).status_code == 204
        await self._trash(client, auth, diary)
        await self._restore(client, auth, diary)
        assert await _rules(client, auth, diary) == []

    async def test_a_rule_that_is_there_is_left_alone(self, client, db_session, auth):
        diary = await _create(client, auth, "Emma")
        before, made_at = await _only_rule(client, auth, diary), await _made_at(db_session, diary)
        await self._trash(client, auth, diary)
        await self._restore(client, auth, diary)
        assert await _only_rule(client, auth, diary) == before
        assert await _made_at(db_session, diary) == made_at

    async def test_a_diary_without_a_name_gets_none(self, client, db_session, auth):
        diary = await _create(client, auth)
        await self._trash(client, auth, diary)
        await self._restore(client, auth, diary)
        assert await _rules(client, auth, diary) == []
        assert await _made_at(db_session, diary) is None


class TestReturnValue:
    """True only when an enabled rule was made or its word changed."""

    async def test_return_values(self, client, db_session, auth):
        diary = await _create(client, auth)
        row = await db_session.get(Diary, uuid.UUID(diary["id"]))

        async def sync(**changes) -> bool:
            for field, value in changes.items():
                setattr(row, field, value)
            changed = await sync_name_rule(db_session, row)
            await db_session.commit()
            return changed

        async def set_rule(**values) -> None:
            await db_session.execute(
                update(AutoCreationRule).where(AutoCreationRule.diary_id == row.id).values(**values)
            )
            await db_session.commit()

        assert await sync() is False  # no name
        assert await sync(subject_name="Emma Rose") is True  # made
        assert await sync() is False  # nothing changed
        assert await sync(subject_name="Emma Kim") is False  # same word
        assert await sync(subject_name="Zoë Kim") is True
        assert await sync(subject_relation="family") is True
        assert await sync(subject_name=None) is False
        await set_rule(enabled=False)
        assert await sync(subject_name="Mia") is False  # followed, but off
        assert (await _only_rule(client, auth, diary))["condition"] == name_condition("Mia")

    async def test_made_off_is_false(self, client, db_session, auth):
        diary = await _create(client, auth)
        row = await db_session.get(Diary, uuid.UUID(diary["id"]))
        row.subject_name = "Emma"
        assert await sync_name_rule(db_session, row, enabled=False) is False
        await db_session.commit()
        assert (await _only_rule(client, auth, diary))["enabled"] is False


def test_clean_condition_goes_through_every_level():
    old = {
        "op": "OR",
        "children": [
            {"field": "title", "op": "equals", "value": " a  b ", "case_sensitive": True},
            {
                "op": "AND",
                "children": [
                    {"field": "location", "op": "contains", "value": "Zoë"},
                ],
            },
        ],
    }
    assert clean_condition(old) == {
        "op": "OR",
        "children": [
            {"field": "title", "op": "equals", "value": "a b"},
            {"op": "AND", "children": [{"field": "location", "op": "contains", "value": "Zoë"}]},
        ],
    }
    assert old["children"][0]["value"] == " a  b "  # the input is not changed
