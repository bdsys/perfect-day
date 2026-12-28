"""Row 141's follow-up: after a real restore an entry that was hidden stays hidden, and
someone made view-only stays so. Only ever narrower than the night, never wider.

The dump, the restore and the list are those of test_deletion_replay.py."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import delete, select, update

from app.models import DiaryPermission, Entry, TakenBackRecord
from app.services import deletion_replay as replay
from app.services import taken_back
from tests.integration.sharing_helpers import accept, invite
from tests.integration.test_deletion_replay import (  # noqa: F401 - backup, quiet: fixtures
    backup,
    get,
    person,
    quiet,
    session,
    sign_in,
    user_id,
    weeks_later,
)
from tests.integration.test_handover import _new_diary

pytestmark = pytest.mark.asyncio

NEW = {"entry_hidden", "member_viewer"}


async def step(client, headers, eid: str, what: str) -> None:
    """One tap on an entry: what the app calls for it."""
    url = f"/v1/entries/{eid}"
    r = {
        "publish": lambda: client.post(f"{url}/publish", headers=headers),
        "publish for us": lambda: client.post(
            f"{url}/publish", json={"audience": "us"}, headers=headers
        ),
        "for us": lambda: client.put(f"{url}/audience", json={"audience": "us"}, headers=headers),
        "for everyone": lambda: client.put(
            f"{url}/audience", json={"audience": "everyone"}, headers=headers
        ),
        "unpublish": lambda: client.post(f"{url}/unpublish", headers=headers),
        "trash": lambda: client.delete(url, headers=headers),
    }[what]
    r = await r()
    assert r.status_code in (200, 204), (what, r.text)


async def entry(client, headers, did: str, *steps: str) -> str:
    r = await client.post(
        f"/v1/diaries/{did}/entries",
        json={"entry_date": date.today().isoformat(), "title": "Park", "body_markdown": "Swings."},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    for what in steps:
        await step(client, headers, r.json()["id"], what)
    return r.json()["id"]


async def joined(client, owner: dict, did: str, name: str, role: str) -> dict:
    headers = await person(client, name)
    sent = await invite(client, owner, did, f"{name}@example.com", role)
    assert (await accept(client, headers, sent["token"])).status_code == 200
    return headers


async def make(client, owner: dict, did: str, name: str, role: str) -> None:
    i = await user_id(f"{name}@example.com")
    r = await client.patch(f"/v1/diaries/{did}/permissions/{i}", json={"role": role}, headers=owner)
    assert r.status_code == 200, r.text


async def status(eid: str) -> str:
    return (await get(Entry, eid)).status


async def roles(did: str) -> dict[uuid.UUID, str]:
    async with session() as db:
        found = await db.execute(
            select(DiaryPermission.user_id, DiaryPermission.role).where(
                DiaryPermission.diary_id == uuid.UUID(did)
            )
        )
        return dict(found.tuples().all())


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------

# (up to the night, after it, what a restore gives)
ORDERS = [
    # Everyone could see it that night: the newest state counts.
    (["publish"], ["for us"], "just_us"),
    (["publish"], ["unpublish"], "draft"),
    (["publish"], ["for us", "for everyone"], "published"),
    (["publish"], ["unpublish", "publish"], "published"),
    (["publish"], ["unpublish", "publish for us"], "just_us"),
    (["publish"], ["for us", "for everyone", "unpublish"], "draft"),
    (["publish"], ["unpublish", "publish", "for us"], "just_us"),
    (["publish"], ["unpublish", "publish for us", "for everyone"], "published"),
    (["publish"], [], "published"),
    # Hidden that night: it stays as it was, whatever came later.
    (["publish for us"], ["for everyone"], "just_us"),
    (["publish for us"], ["for everyone", "for us"], "just_us"),
    (["publish for us"], ["for everyone", "unpublish"], "just_us"),
    (["publish", "for us"], ["for everyone"], "just_us"),
    ([], ["publish"], "draft"),
    ([], ["publish for us"], "draft"),
    ([], ["publish", "for us"], "draft"),
    (["publish", "unpublish"], ["publish"], "draft"),
]


async def test_every_order_of_the_three_states(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    b = await joined(client, a, did, "ben", "viewer")
    ids = [await entry(client, a, did, *before) for before, _, _ in ORDERS]
    backup.night()
    for eid, (_, after, _) in zip(ids, ORDERS, strict=True):
        for what in after:
            await step(client, a, eid, what)
    today = [await status(eid) for eid in ids]

    plan = await backup.restore()

    assert [await status(eid) for eid in ids] == [wanted for *_, wanted in ORDERS]
    b = await sign_in(client, "ben")
    for eid, now, (*_, wanted) in zip(ids, today, ORDERS, strict=True):
        seen = (await client.get(f"/v1/entries/{eid}", headers=b)).status_code == 200
        assert seen == (wanted == "published")
        assert not seen or now == "published"  # never wider than it is today
    drafts = [eid for eid, o in zip(ids, ORDERS, strict=True) if o[2] == "draft"]
    assert all([(await get(Entry, eid)).published_at is None for eid in drafts])
    # The second time there is nothing left to do.
    again = await backup.apply()
    assert again.small.missing == [] and again.small.states == {}
    assert [await status(eid) for eid in ids] == [wanted for *_, wanted in ORDERS]
    assert plan.small.states  # there was something the first time


async def test_the_plan_counts_them_and_the_drill_looks(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    await joined(client, a, did, "ben", "editor")
    one, two = [await entry(client, a, did, "publish") for _ in range(2)]
    backup.night()
    await step(client, a, one, "for us")
    await step(client, a, two, "unpublish")
    await make(client, a, did, "ben", "viewer")
    await backup.save_list()
    assert b"Park" not in backup.files[0] and b"ana@" not in backup.files[0]
    backup.load()

    plan = await backup.plan()
    async with session() as db:
        shown = await replay.preview(db, plan, datetime.now(UTC))
    assert shown.counts == {"entries hidden again": 2, "made view-only again": 1}
    assert any("(--keep entry_hidden)" in line for line in shown.lines)

    await backup.apply()
    async with session() as db:
        assert not any((await replay.still_active(db)).values())
        # Had it not worked, the drill would say so.
        await db.execute(update(Entry).values(status="published"))
        await db.execute(update(DiaryPermission).values(role="editor"))
        await db.execute(delete(TakenBackRecord).where(TakenBackRecord.state == "back"))
        showing = await replay.still_active(db)
        assert showing["entry_hidden"] == {uuid.UUID(one), uuid.UUID(two)}
        assert len(showing["member_viewer"]) == 1
        await db.rollback()


async def test_a_second_restore_of_an_even_older_night(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    await joined(client, a, did, "ben", "editor")
    hidden, shared = [await entry(client, a, did, "publish") for _ in range(2)]
    backup.night()
    for eid in (hidden, shared):
        await step(client, a, eid, "for us")
    await step(client, a, shared, "for everyone")
    await make(client, a, did, "ben", "viewer")
    await backup.restore()
    backup.files.clear()  # the list of the first restore holds what it repeated
    await backup.restore()
    assert [await status(e) for e in (hidden, shared)] == ["just_us", "published"]
    assert list((await roles(did)).values()) == ["viewer"]


async def test_trashed_erased_and_not_there_that_night(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    trashed, erased = [await entry(client, a, did, "publish") for _ in range(2)]
    backup.night()
    later = await entry(client, a, did, "publish", "for us")
    for eid in (trashed, erased):
        await step(client, a, eid, "for us")
        await step(client, a, eid, "trash")
    async with session() as db:
        await db.execute(
            update(Entry)
            .where(Entry.id == uuid.UUID(erased))
            .values(deleted_at=datetime.now(UTC) - timedelta(days=60))
        )
        await db.commit()
    from app.workers.erase import erase_named

    await erase_named([uuid.UUID(erased)], [])
    assert await get(Entry, erased) is None

    await backup.restore()

    assert await get(Entry, later) is None and await get(Entry, erased) is None
    assert (await get(Entry, trashed)).deleted_at is not None
    a = await sign_in(client, "ana")
    r = await client.post(f"/v1/entries/{trashed}/restore", headers=a)
    assert r.status_code == 200, r.text
    assert await status(trashed) == "just_us"  # out of the trash it is still hidden


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


async def test_an_editor_made_a_viewer_stays_a_viewer(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    for name, role in (("ben", "editor"), ("cleo", "editor"), ("dan", "viewer")):
        await joined(client, a, did, name, role)
    private = await entry(client, a, did, "publish for us")
    backup.night()
    await make(client, a, did, "ben", "viewer")
    await make(client, a, did, "cleo", "viewer")
    await make(client, a, did, "cleo", "editor")  # and an editor again
    await make(client, a, did, "dan", "editor")  # wider than that night: not repeated

    await backup.restore()

    ids = {n: await user_id(f"{n}@example.com") for n in ("ben", "cleo", "dan")}
    assert await roles(did) == {ids["ben"]: "viewer", ids["cleo"]: "editor", ids["dan"]: "viewer"}
    b = await sign_in(client, "ben")
    assert (await client.get(f"/v1/entries/{private}", headers=b)).status_code == 404


async def test_an_invitation_that_night_does_not_make_them_an_editor(
    client,
    backup,  # noqa: F811
):
    """That night they had not said yes yet, so the restore brings the invitation back."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    people = {}
    for name in ("ben", "cleo"):
        await person(client, name)
        people[name] = await invite(client, a, did, f"{name}@example.com", "editor")
    backup.night()
    for name, sent in people.items():
        assert (await accept(client, await sign_in(client, name), sent["token"])).status_code == 200
        await make(client, a, did, name, "viewer")
    await make(client, a, did, "cleo", "editor")

    await backup.restore()

    assert await roles(did) == {}
    for name, sent in people.items():
        assert (await accept(client, await sign_in(client, name), sent["token"])).status_code == 200
    assert await roles(did) == {
        await user_id("ben@example.com"): "viewer",
        await user_id("cleo@example.com"): "editor",
    }


# ---------------------------------------------------------------------------
# Keep, late, and other releases
# ---------------------------------------------------------------------------


async def test_keep_them_as_the_night_had_them(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    await joined(client, a, did, "ben", "editor")
    eid = await entry(client, a, did, "publish")
    backup.night()
    await step(client, a, eid, "for us")
    await make(client, a, did, "ben", "viewer")
    for keep in (["entry_hidden"], []):  # the next restore remembers it
        await backup.restore(keep=keep)
        assert await status(eid) == "published"
        assert list((await roles(did)).values()) == ["viewer"]


async def test_the_list_put_over_later_leaves_what_was_shared_since(
    client,
    backup,  # noqa: F811
):
    """The restore was done without the list, so the database doesn't know that these were
    hidden once. What the parent has shared since then stays shared."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    await joined(client, a, did, "ben", "viewer")
    await joined(client, a, did, "cleo", "editor")
    hidden = await entry(client, a, did, "publish")
    draft = await entry(client, a, did)
    backup.night()
    await step(client, a, hidden, "for us")
    for what in ("publish", "unpublish"):
        await step(client, a, draft, what)
    for role in ("editor", "viewer"):
        await make(client, a, did, "ben", role)
    await make(client, a, did, "cleo", "viewer")
    await backup.save_list()
    backup.load()
    await backup.apply(without_list=True)
    a = await sign_in(client, "ana")
    await step(client, a, draft, "publish")
    await make(client, a, did, "ben", "editor")
    await backup.save_list()

    await backup.apply(after_restore=False)

    assert await status(hidden) == "just_us" and await status(draft) == "published"
    assert await roles(did) == {
        await user_id("ben@example.com"): "editor",
        await user_id("cleo@example.com"): "viewer",
    }
    # And the next restore of that night says the same of all but the night's own state.
    backup.files.clear()
    await backup.restore()
    assert await status(hidden) == "just_us" and await status(draft) == "draft"


async def test_hidden_since_a_restore_keeps_its_newest_state(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    eid = await entry(client, a, did, "publish")
    backup.night()
    await step(client, a, eid, "for us")
    await backup.save_list()
    backup.load()
    await backup.apply(without_list=True)
    a = await sign_in(client, "ana")
    await step(client, a, eid, "unpublish")
    await backup.save_list()
    plan = await backup.apply(after_restore=False)
    assert plan.small.changed_since == {("entry_hidden", uuid.UUID(eid))}
    assert await status(eid) == "draft"
    backup.files.clear()
    await backup.restore()
    assert await status(eid) == "draft"


async def test_a_restore_by_the_release_before_this(client, backup):  # noqa: F811
    """It reads the same file, keeps the records and hides nothing. The drill of the next
    release sees that, and putting the list over again puts it right."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    await joined(client, a, did, "ben", "editor")
    eid = await entry(client, a, did, "publish")
    backup.night()
    await step(client, a, eid, "for us")
    await make(client, a, did, "ben", "viewer")
    older = {k: v for k, v in taken_back.KINDS.items() if k not in NEW}
    with patch.dict(taken_back.KINDS, older, clear=True):
        await backup.restore()
    assert await status(eid) == "published"
    async with session() as db:
        assert {k for k, i in (await replay.still_active(db)).items() if i} == NEW

    await backup.apply(after_restore=False)

    assert await status(eid) == "just_us"
    assert list((await roles(did)).values()) == ["viewer"]


async def test_shared_again_long_after_the_clean_up(client, backup):  # noqa: F811
    """Hidden, the clean-up came by, and shared again months later. An old list file only
    knows that it was hidden: the newer one says the rest."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    eid = await entry(client, a, did, "publish")
    backup.night()
    await step(client, a, eid, "for us")
    now = datetime.now(UTC)
    async with session() as db:
        await db.execute(update(TakenBackRecord).values(at=now - timedelta(days=200)))
        await db.commit()
    await backup.save_list()
    async with session() as db:
        assert await taken_back.prune(db, now) == 0
        await db.commit()
    await step(client, a, eid, "for everyone")
    await backup.restore()
    assert await status(eid) == "published"


async def test_a_diary_erased_for_good_is_no_error(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    eid = await entry(client, a, did, "publish")
    backup.night()
    await step(client, a, eid, "for us")
    r = await client.delete(f"/v1/diaries/{did}", headers=a)
    assert r.status_code in (200, 204), r.text
    await weeks_later()
    assert await get(Entry, eid) is None
    await backup.restore()
    assert await get(Entry, eid) is None
