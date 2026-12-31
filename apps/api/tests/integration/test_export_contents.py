"""Who gets what in "Download my data" (row 159).

Design: docs/superpowers/specs/2026-12-30-data-export-design.md § What is in it.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import text, update

from app.models import (
    AutoCreationRule,
    CommentMention,
    DiaryPermission,
    Enrichment,
    Entry,
    EntryTag,
    Party,
    PartyRsvp,
    Photo,
    SpecialDayChoice,
    WishList,
    WishListClaim,
    WishListItem,
)
from app.services.export.choices import Choices
from app.services.export.contents import Export, build
from tests.fixtures.factories import make_entry, make_entry_photo, make_event, make_photo
from tests.integration.talk_helpers import comment, make_family, react, react_to, share

TAKEN = datetime(2026, 12, 14, 20, 0, 5, tzinfo=UTC)
RULE = {
    "op": "AND",
    "children": [
        {"field": "title", "op": "contains", "value": "party"},
        {"field": "attendee_email", "op": "contains", "value": "gran@example.com"},
    ],
}


@pytest.fixture
async def f(db_session):
    """Sam owns Nora's Diary, Ana edits it, Mary views it, Eve is not in it."""
    f = await make_family(db_session)
    await db_session.execute(
        update(DiaryPermission).where(DiaryPermission.user_id == f.ana.id).values(role="editor")
    )
    f.draft = await make_entry(db_session, f.diary, title="A draft", status="draft")
    f.private = await make_entry(db_session, f.diary, title="Between us", status="just_us")
    return f


async def _export(db, who, diaries=(), **kw) -> Export:
    chosen = {"other_photos": True, "account": True, "drafts": True} | kw
    return await build(db, who, Choices(diary_ids=[d.id for d in diaries], **chosen))


async def _photo(db, user, entry=None, **kw) -> Photo:
    photo = await make_photo(db, user=user, taken_at=TAKEN, lat=47.6, lon=-122.3, **kw)
    if entry is not None:
        await make_entry_photo(db, entry=entry, photo=photo)
    await db.commit()
    return photo


def _titles(export: Export) -> set[str | None]:
    return {e.title for d in export.diaries for e in d.entries}


async def test_the_owner_gets_every_entry_with_what_it_is(db_session, f):
    e = await _export(db_session, f.owner, [f.diary])
    assert {(x.title, x.status) for x in e.diaries[0].entries} == {
        ("Swings at Maple Park", "published"),
        ("A draft", "draft"),
        ("Between us", "just_us"),
    }
    e = await _export(db_session, f.owner, [f.diary], drafts=False)
    assert _titles(e) == {"Swings at Maple Park"}


@pytest.mark.parametrize("who", ["ana", "mary", "eve"])
async def test_nobody_gets_a_diary_that_isnt_theirs(db_session, f, who):
    mine = await _photo(db_session, getattr(f, who), f.entry)
    await _photo(db_session, f.owner, f.entry)
    e = await _export(db_session, getattr(f, who), [f.diary])
    assert e.diaries == []
    assert [p.id for p in e.photos] == [mine.id]
    for secret in ("Swings", "Between us", "A draft"):
        assert secret not in e.model_dump_json()


async def test_an_entry_in_the_trash_isnt_in_it(db_session, f):
    await db_session.execute(
        update(Entry).where(Entry.id == f.entry.id).values(deleted_at=datetime.now(UTC))
    )
    await db_session.commit()
    assert "Swings at Maple Park" not in _titles(await _export(db_session, f.owner, [f.diary]))
    f.diary.deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _export(db_session, f.owner, [f.diary])).diaries == []


async def test_other_peoples_photos_say_nothing_of_when_and_where(db_session, f):
    hers = await _photo(db_session, f.ana, f.entry, mime_type="image/heic")
    own = await _photo(db_session, f.owner, f.entry)
    e = await _export(db_session, f.owner, [f.diary])
    photos = {p.id: p for p in e.photos}
    p = photos[hers.id]
    assert (p.yours, p.taken_at, p.lat, p.lon, p.type) == (False, None, None, None, "image/jpeg")
    assert p.file == f"{f.entry.entry_date} {hers.id.hex[:8]}.jpg"
    p = photos[own.id]
    assert (p.yours, p.taken_at, float(p.lat), float(p.lon)) == (True, TAKEN, 47.6, -122.3)
    assert p.file == f"2026-12-14 20.00.05 {own.id.hex[:8]}.jpg"
    assert set(e.diaries[0].entries[0].photo_ids) <= set(photos)


async def test_a_photo_only_on_a_draft_isnt_lost_when_drafts_are_left_out(db_session, f):
    photo = await _photo(db_session, f.owner, f.draft)
    with_drafts = await _export(db_session, f.owner, [f.diary], other_photos=False)
    assert [p.id for p in with_drafts.photos] == [photo.id]
    without = await _export(db_session, f.owner, [f.diary], drafts=False)
    assert [p.id for p in without.photos] == [photo.id]


async def test_photos_as_chosen(db_session, f):
    in_diary = await _photo(db_session, f.owner, f.entry)
    loose = await _photo(db_session, f.owner)
    gone = await _photo(db_session, f.owner)
    gone.deleted_at = datetime.now(UTC)
    await db_session.commit()

    async def got(*diaries, **kw):
        return {p.id for p in (await _export(db_session, f.owner, diaries, **kw)).photos}

    assert await got(f.diary) == {in_diary.id, loose.id}
    assert await got(f.diary, other_photos=False) == {in_diary.id}
    assert await got() == {loose.id}  # not those of a diary that was unticked


async def test_what_people_said(db_session, f):
    said = await comment(db_session, f.entry, f.mary, "Look, @Ana!")
    under = await comment(db_session, f.entry, f.ana, "She does", to=said)
    await react_to(db_session, under, f.mary, "yay")
    said.gif_slug = "happy-dance"
    db_session.add(CommentMention(comment_id=said.id, user_id=f.ana.id, name="Ana"))
    await react(db_session, f.entry, f.mary, "love")
    e = await _export(db_session, f.owner, [f.diary])
    entry = next(x for x in e.diaries[0].entries if x.id == f.entry.id)
    (c, reply) = entry.comments
    assert (reply.text, reply.reply_to, c.reply_to) == ("She does", said.id, None)
    assert [(r.by, r.kind) for r in reply.reactions] == [("Mary", "yay")]
    assert c.reactions == []
    assert (c.by, c.text, c.mentions) == ("Mary", "Look, @Ana!", ["Ana"])
    assert c.gif == "https://klipy.com/gifs/happy-dance"
    assert [(r.by, r.kind) for r in entry.reactions] == [("Mary", "love")]


async def test_their_own_comments_elsewhere_while_they_can_open_the_entry(db_session, f):
    await comment(db_session, f.entry, f.mary, "So high!")
    await comment(db_session, f.entry, f.owner, "Not hers")

    async def hers():
        e = await _export(db_session, f.mary)
        return [(c.text, c.entry_date, c.diary) for c in e.comments_elsewhere]

    assert await hers() == [("So high!", f.entry.entry_date, "Nora's Diary")]
    f.entry.status = "just_us"
    await db_session.commit()
    assert await hers() == []
    f.entry.status = "published"
    await db_session.execute(
        DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.mary.id)
    )
    await db_session.commit()
    assert await hers() == []
    # Tagged, she can open it again, but is never told the diary's name.
    db_session.add(EntryTag(entry_id=f.entry.id, user_id=f.mary.id, tagged_by_user_id=f.owner.id))
    await db_session.commit()
    assert await hers() == [("So high!", f.entry.entry_date, None)]
    assert "Nora" not in (await _export(db_session, f.mary)).model_dump_json()


async def test_the_rest_of_a_diary(db_session, f):
    f.diary.birth_date, f.diary.location_name = date(2024, 5, 1), "Seattle"
    await make_event(
        db_session,
        entry=f.entry,
        occurred_at=TAKEN,
        payload={
            "summary": "Park",
            "description": "Bring snacks",
            "location": "1 Maple St",
            "attendees": [{"email": "guest@example.com", "displayName": "Guesty"}],
        },
    )
    db_session.add_all(
        [
            *(
                Enrichment(
                    entry_id=f.entry.id,
                    kind="weather",
                    payload={"condition": sky},
                    captured_for_at=datetime(2026, 7, day, tzinfo=UTC),
                    fetched_at=TAKEN,
                )
                for day, sky in ((2, "Rain"), (1, "Sunny"))
            ),
            EntryTag(entry_id=f.entry.id, user_id=f.eve.id, tagged_by_user_id=f.owner.id),
            AutoCreationRule(diary_id=f.diary.id, name="Parties", condition=RULE, options={}),
        ]
    )
    gifts = WishList(diary_id=f.diary.id, title="Turning 3", list_date=date(2027, 5, 1))
    db_session.add(gifts)
    await db_session.flush()
    kite = WishListItem(wish_list_id=gifts.id, position=0, name="Kite", many=False)
    party = Party(
        diary_id=f.diary.id,
        title="Party",
        party_date=date(2027, 5, 1),
        start_time=time(14, 0),
        wish_list_id=gifts.id,
    )
    db_session.add_all([kite, party])
    await db_session.flush()
    db_session.add_all(
        [
            WishListClaim(item_id=kite.id, user_id=f.mary.id),
            PartyRsvp(
                party_id=party.id,
                name="Pat",
                answer="yes",
                adults=1,
                children=2,
                food_note="Peanut allergy",
                secret_hash="hash-1",  # noqa: S106
            ),
        ]
    )
    await db_session.commit()
    e = await _export(db_session, f.owner, [f.diary])
    (d,) = e.diaries
    assert (d.birth_date, d.home, d.name) == (date(2024, 5, 1), "Seattle", "Nora's Diary")
    assert {(p.name, p.role) for p in d.people} == {("Mary", "viewer"), ("Ana", "editor")}
    assert [r.name for r in d.rules] == ["Parties"]
    entry = next(x for x in d.entries if x.id == f.entry.id)
    assert entry.tagged == ["Eve"]
    assert [(w.date, w.condition) for w in entry.weather] == [
        ("2026-07-01", "Sunny"),
        ("2026-07-02", "Rain"),
    ]
    (event,) = entry.events
    assert (event.title, event.notes, event.place) == ("Park", "Bring snacks", "1 Maple St")
    assert d.wish_lists[0].gifts[0].claimed_by == ["Mary"]
    (answer,) = d.invitations[0].answers
    assert (answer.name, answer.answer, answer.adults, answer.children) == ("Pat", "yes", 1, 2)
    text = e.model_dump_json()
    for left_out in ("Peanut", "guest@example.com", "gran@example.com", "Guesty", "hash-1"):
        assert left_out not in text


async def test_the_account_and_nobody_elses_address(db_session, f):
    f.mary.display_name = None  # without a name the owner sees an address in some places
    db_session.add(SpecialDayChoice(user_id=f.owner.id, day="halloween", is_on=False))
    await db_session.commit()
    await comment(db_session, f.entry, f.mary, "Hi")
    e = await _export(db_session, f.owner, [f.diary])
    assert (e.account.email, e.account.name, e.account.plan) == (f.owner.email, "Sam", "family")
    assert [(s.day, s.on) for s in e.account.special_days] == [("halloween", False)]
    text = json.dumps(e.model_dump(mode="json"))
    assert text.count("@") == text.count(f.owner.email)
    assert (await _export(db_session, f.owner, [f.diary], account=False)).account is None


async def test_the_entry_text_is_as_it_was_typed(db_session, f):
    f.entry.body_markdown = "Zoë said:\n- <b>higher</b>"
    await db_session.commit()
    e = await _export(db_session, f.owner, [f.diary])
    text = next(x.text for x in e.diaries[0].entries if x.id == f.entry.id)
    assert text == "Zoë said:\n- <b>higher</b>"


async def test_the_same_in_two_diaries(db_session, f):
    from tests.fixtures.factories import make_diary

    other = await make_diary(db_session, f.owner, name="Theo's Diary")
    later = await make_entry(
        db_session, other, status="published", entry_date=f.entry.entry_date + timedelta(days=3)
    )
    await share(db_session, other, f.ana, role="editor")
    hers = await _photo(db_session, f.ana, f.entry)
    await make_entry_photo(db_session, entry=later, photo=hers)
    await db_session.commit()
    e = await _export(db_session, f.owner, [f.diary, other])
    (p,) = e.photos  # once, under one name, whichever file it is in
    one = await _export(db_session, f.owner, [other])
    assert one.photos[0].file == p.file


async def test_more_photos_than_a_query_may_have_parameters(db_session):
    """Postgres takes 32,767. A Family account can hold more photos than that."""
    f = await make_family(db_session)
    many = {"n": 33_000, "who": f.mary.id, "entry": f.entry.id}
    await db_session.execute(
        text(
            "INSERT INTO photos (id, user_id, s3_key, mime_type, bytes, source, dek_ciphertext)"
            " SELECT gen_random_uuid(), :who, 'many/' || n, 'image/jpeg', 1, 'upload', 'x'"
            " FROM generate_series(1, :n) n"
        ),
        many,
    )
    await db_session.execute(
        text(
            "INSERT INTO entry_photos (entry_id, photo_id)"
            " SELECT :entry, id FROM photos WHERE s3_key LIKE 'many/%'"
        ),
        many,
    )
    await db_session.commit()
    e = await _export(db_session, f.owner, [f.diary])
    assert len(e.photos) == 33_000
