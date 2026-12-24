"""Searching a diary's entries (backlog P-5): what is found, by whom, and that the words
stay private."""

from __future__ import annotations

import time
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update

from app.models import Entry
from tests.fixtures.factories import make_event
from tests.integration.sharing_helpers import accept, invite, make_shared_diary, register, set_tier


async def add(
    client: AsyncClient, auth: dict, diary_id: str, day: str, title, body, *, published=True
):
    r = await client.post(
        f"/v1/diaries/{diary_id}/entries",
        json={"entry_date": day, "title": title, "body_markdown": body},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    entry_id = r.json()["id"]
    if published:
        r = await client.post(f"/v1/entries/{entry_id}/publish", headers=auth)
        assert r.status_code == 200, r.text
    return entry_id


async def search(client: AsyncClient, auth: dict, diary_id: str, q: str) -> dict:
    r = await client.post(f"/v1/diaries/{diary_id}/entries/search", json={"q": q}, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


async def ids(client: AsyncClient, auth: dict, diary_id: str, q: str) -> list[str]:
    return [e["id"] for e in (await search(client, auth, diary_id, q))["entries"]]


async def join(client: AsyncClient, owner: dict, diary_id: str, email: str, role="viewer") -> dict:
    auth = await register(client, email)
    token = (await invite(client, owner, diary_id, email, role))["token"]
    assert (await accept(client, auth, token)).status_code == 200
    return auth


class TestWhatIsFound:
    async def test_words_in_the_title_or_the_text_in_any_order_and_part_of_a_word(self, client):
        owner, diary = await make_shared_diary(client, "s1@example.com")
        zoo = await add(client, owner, diary, "2026-05-01", "Zoo day", "We fed the giraffes.")
        park = await add(client, owner, diary, "2026-06-01", "Park", "Swings, then\nthe zoo shop.")

        assert await ids(client, owner, diary, "zoo") == [park, zoo]  # newest day first
        assert await ids(client, owner, diary, "GIRAFFE zoo") == [zoo]  # one in each
        assert await ids(client, owner, diary, "  swing ") == [park]
        assert await ids(client, owner, diary, "giraffes swings") == []  # in different entries
        assert await ids(client, owner, diary, "dayWe") == []  # not across title and text

    async def test_what_a_result_holds(self, client):
        owner, diary = await make_shared_diary(client, "s2@example.com")
        entry = await add(client, owner, diary, "2026-05-01", None, "At the zoo.", published=False)
        assert await search(client, owner, diary, "zoo") == {
            "entries": [
                {
                    "id": entry,
                    "title": None,
                    "entry_date": "2026-05-01",
                    "entry_end_date": None,
                    "status": "draft",
                    "snippet": "At the zoo.",
                }
            ],
            "more": False,
        }

    async def test_accents_capitals_and_curly_quotes_do_not_matter(self, client):
        owner, diary = await make_shared_diary(client, "s3@example.com")
        a = await add(client, owner, diary, "2026-05-01", "JOSÉ", "Emma's caf\u00e9, Straße, МАМА.")
        for q in ("jose", "José", "Jose\u0301", "Emma’s", "cafe", "CAFÉ", "мама", "“”"):
            assert await ids(client, owner, diary, q) == ([a] if q != "“”" else []), q
        b = await add(client, owner, diary, "2026-05-02", None, "It’s “fun” cafe\u0301.")
        assert await ids(client, owner, diary, 'it\'s "fun" café') == [b]

    async def test_wildcards_and_other_odd_characters_are_ordinary(self, client):
        owner, diary = await make_shared_diary(client, "s4@example.com")
        plain = await add(client, owner, diary, "2026-05-01", "100 days", "aXb. O'Brien; DROP")
        odd = await add(client, owner, diary, "2026-05-02", "100% a_b", "back\\slash [0-9]+")
        for q in ("%", "_", "\\", "100%", "a_b", "back\\s", "[0-9]+", "%_"):
            expected = [] if q == "%_" else [odd]
            assert await ids(client, owner, diary, q) == expected, q
        assert await ids(client, owner, diary, "o'brien; drop") == [plain]
        # A null character is dropped, as in all typed text (InputModel).
        assert await ids(client, owner, diary, "100\x00 days") == [plain]

    async def test_long_input(self, client):
        owner, diary = await make_shared_diary(client, "s5@example.com")
        sentence = "One two three four five six seven eight nine ten eleven twelve."
        a = await add(client, owner, diary, "2026-05-01", None, f"First. {sentence} Last.")
        await add(client, owner, diary, "2026-05-02", None, " ".join(sentence.split()[::-1]))
        assert await ids(client, owner, diary, sentence) == [a]  # as it stands
        url = f"/v1/diaries/{diary}/entries/search"
        r = await client.post(url, json={"q": "z" * 200}, headers=owner)
        assert (r.status_code, r.json()["entries"]) == (200, [])
        for bad in ("z" * 201, "", "   ", "\x00", None):
            r = await client.post(url, json={"q": bad}, headers=owner)
            assert r.status_code == 422, bad

    async def test_deleted_entries_and_other_diaries_are_not_found(self, client):
        owner, diary = await make_shared_diary(client, "s6@example.com", tier="family")
        gone = await add(client, owner, diary, "2026-05-01", "Zoo", "Zoo")
        await client.delete(f"/v1/entries/{gone}", headers=owner)
        r = await client.post(
            "/v1/diaries", json={"name": "Other", "timezone": "UTC"}, headers=owner
        )
        await add(client, owner, r.json()["id"], "2026-05-01", "Zoo", "Zoo")
        assert await ids(client, owner, diary, "zoo") == []

    async def test_at_most_fifty_and_whether_there_are_more_in_a_big_diary(
        self, client, db_session
    ):
        owner, diary = await make_shared_diary(client, "s7@example.com")
        # 5,000 entries of about 1,200 characters: a diary with one a day for 13 years.
        await db_session.execute(
            text(
                "INSERT INTO entries (id, diary_id, entry_date, title, body_markdown, status, "
                "created_by) SELECT gen_random_uuid(), CAST(:diary AS uuid), "
                "date '2010-01-01' + n, 'Day ' || n, repeat('Señor Pérez fed the ducks. ', 45) "
                "|| CASE WHEN n % 100 = 0 THEN 'giraffe' WHEN n % 97 = 0 THEN 'lion' "
                "ELSE '' END, 'published', 'auto' FROM generate_series(1, 5000) n"
            ),
            {"diary": diary},
        )
        await db_session.commit()

        started = time.monotonic()
        fifty = await search(client, owner, diary, "señor GIRAFFE")
        took = time.monotonic() - started
        assert (len(fifty["entries"]), fifty["more"]) == (50, False)
        assert fifty["entries"][0]["title"] == "Day 5000"
        assert fifty["entries"][0]["snippet"].startswith("Señor Pérez fed the ducks.")
        lots = await search(client, owner, diary, "lion")
        assert (len(lots["entries"]), lots["more"]) == (50, True)
        assert took < 5  # generous: CI machines are shared; seconds would mean a real problem


class TestWhoFindsWhat:
    async def test_a_viewer_cannot_tell_a_draft_or_deleted_entry_has_the_word(self, client):
        owner, diary = await make_shared_diary(client, "p1@example.com")
        viewer = await join(client, owner, diary, "p1v@example.com")
        shown = await add(client, owner, diary, "2026-05-01", "Zoo", "Published zoo.")
        nothing = await search(client, viewer, diary, "nowhere")
        zoo = await search(client, viewer, diary, "zoo")
        assert [e["id"] for e in zoo["entries"]] == [shown]

        for n in range(51):  # enough to make "there are more" true if drafts counted
            await add(client, owner, diary, "2026-05-02", "Zoo", "Surprise party", published=False)
        gone = await add(client, owner, diary, "2026-05-03", "Zoo", "Surprise party")
        await client.delete(f"/v1/entries/{gone}", headers=owner)

        assert await search(client, viewer, diary, "surprise") == nothing
        assert await search(client, viewer, diary, "zoo") == zoo
        for_owner = await search(client, owner, diary, "zoo")
        assert for_owner["more"] is True
        assert {e["status"] for e in for_owner["entries"]} == {"draft"}

    async def test_unpublishing_takes_an_entry_out_of_a_viewers_reach(self, client):
        owner, diary = await make_shared_diary(client, "p2@example.com")
        viewer = await join(client, owner, diary, "p2v@example.com")
        entry = await add(client, owner, diary, "2026-05-01", "Zoo", "Text.")
        assert await ids(client, viewer, diary, "zoo") == [entry]
        await client.post(f"/v1/entries/{entry}/unpublish", headers=owner)
        assert await ids(client, viewer, diary, "zoo") == []

    async def test_what_is_hidden_from_viewers_never_matches(self, client, db_session):
        """Only the title and text are searched: not the calendar event, the place, or the
        AI's waiting version, for the owner either."""
        owner, diary = await make_shared_diary(client, "p3@example.com")
        viewer = await join(client, owner, diary, "p3v@example.com")
        entry = await add(client, owner, diary, "2026-05-01", "Morning", "A quiet one.")
        stored = await db_session.scalar(select(Entry).where(Entry.id == uuid.UUID(entry)))
        await make_event(
            db_session,
            entry=stored,
            payload={
                "summary": "HIDDENsummary",
                "location": "12 HIDDENstreet",
                "description": "HIDDENnotes",
                "start": {"dateTime": "2026-05-01T09:00:00Z"},
                "end": {"dateTime": "2026-05-01T10:00:00Z"},
                "attendees": [{"email": "hiddenguest@example.com", "displayName": "HIDDENguest"}],
                "status": "confirmed",
            },
        )
        await db_session.execute(
            update(Entry)
            .where(Entry.id == stored.id)
            .values(
                location_name="HIDDENtown",
                lat=47.606209,
                lon=-122.332071,
                location_source="parent",
                suggested_title="HIDDENtitle",
                suggested_body_markdown="HIDDENversion",
                suggested_body_source="llm",
            )
        )
        await db_session.commit()
        for auth in (viewer, owner):
            assert await ids(client, auth, diary, "morning quiet") == [entry]
            for q in ("hidden", "street", "47.6", "122.33", "hiddenguest@example.com"):
                assert (await search(client, auth, diary, q)) == {"entries": [], "more": False}, q
        assert "HIDDEN" not in str(await search(client, viewer, diary, "morning"))

    async def test_an_editor_finds_drafts_until_the_owner_leaves_family(self, client):
        owner, diary = await make_shared_diary(client, "p4@example.com", tier="family")
        editor = await join(client, owner, diary, "p4e@example.com", role="editor")
        draft = await add(client, owner, diary, "2026-05-01", "Zoo", "Text.", published=False)
        assert await ids(client, editor, diary, "zoo") == [draft]
        await set_tier("p4@example.com", "free")
        assert await ids(client, editor, diary, "zoo") == []

    async def test_someone_outside_or_removed_gets_the_usual_404(self, client):
        owner, diary = await make_shared_diary(client, "p5@example.com")
        viewer = await join(client, owner, diary, "p5v@example.com")
        me = (await client.get("/v1/auth/me", headers=viewer)).json()["id"]
        await add(client, owner, diary, "2026-05-01", "Zoo", "Text.")
        url = f"/v1/diaries/{diary}/entries/search"
        assert (await client.post(url, json={"q": "zoo"}, headers=viewer)).status_code == 200
        r = await client.delete(f"/v1/diaries/{diary}/permissions/{me}", headers=owner)
        assert r.status_code in (200, 204), r.text
        outsider = await register(client, "p5o@example.com")
        for auth in (viewer, outsider):
            assert (await client.post(url, json={"q": "zoo"}, headers=auth)).status_code == 404
        assert (await client.post(url, json={"q": "zoo"})).status_code == 401


class TestTheWordsStayPrivate:
    async def test_they_can_not_be_sent_in_the_address(self, client):
        """The access logs of the API and of Caddy record the address, query included."""
        owner, diary = await make_shared_diary(client, "l1@example.com")
        url = f"/v1/diaries/{diary}/entries/search"
        assert (await client.post(url, params={"q": "zoo"}, headers=owner)).status_code == 422
        assert (await client.get(url, params={"q": "zoo"}, headers=owner)).status_code == 405

    @pytest.mark.parametrize("q", ["SECRETWORD", "SECRETWORD " * 30])
    async def test_nothing_the_app_logs_holds_them(self, client, capsys, q):
        owner, diary = await make_shared_diary(client, "l2@example.com")
        capsys.readouterr()
        r = await client.post(f"/v1/diaries/{diary}/entries/search", json={"q": q}, headers=owner)
        assert r.status_code == (200 if len(q) < 200 else 422)
        out = capsys.readouterr()
        assert "SECRETWORD" not in out.out + out.err
