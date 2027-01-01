"""The month view of a diary (backlog P-7): which days have entries, for whom."""

from __future__ import annotations

from datetime import UTC, datetime

from httpx import AsyncClient

from tests.integration.sharing_helpers import (
    accept,
    invite,
    make_shared_diary,
    register,
    set_tier,
)


async def add(
    client: AsyncClient,
    auth: dict,
    diary_id: str,
    day: str,
    title: str | None = None,
    *,
    end: str | None = None,
    published: bool = True,
) -> str:
    r = await client.post(
        f"/v1/diaries/{diary_id}/entries",
        json={"entry_date": day, "entry_end_date": end, "title": title, "body_markdown": "Text."},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    entry_id = r.json()["id"]
    if published:
        r = await client.post(f"/v1/entries/{entry_id}/publish", headers=auth)
        assert r.status_code == 200, r.text
    return entry_id


async def month(client: AsyncClient, auth: dict, diary_id: str, m: str | None = None) -> dict:
    r = await client.get(
        f"/v1/diaries/{diary_id}/entries/month", params={"month": m} if m else {}, headers=auth
    )
    assert r.status_code == 200, r.text
    return r.json()


async def join(client: AsyncClient, owner: dict, diary_id: str, email: str, role="viewer") -> dict:
    auth = await register(client, email)
    token = (await invite(client, owner, diary_id, email, role))["token"]
    assert (await accept(client, auth, token)).status_code == 200
    return auth


class TestMonth:
    async def test_the_months_entries_oldest_first_with_what_the_page_needs(self, client):
        owner, diary = await make_shared_diary(client, "m1@example.com")
        second = await add(client, owner, diary, "2026-03-14", "Swings")
        first = await add(client, owner, diary, "2026-03-02", None, published=False)
        await add(client, owner, diary, "2026-04-01", "Next month")

        got = await month(client, owner, diary, "2026-03")

        assert got["month"] == "2026-03"
        assert got["entries"] == [
            {
                "id": first,
                "title": None,
                "entry_date": "2026-03-02",
                "entry_end_date": None,
                "status": "draft",
            },
            {
                "id": second,
                "title": "Swings",
                "entry_date": "2026-03-14",
                "entry_end_date": None,
                "status": "published",
            },
        ]

    async def test_an_entry_over_two_months_is_in_both(self, client):
        owner, diary = await make_shared_diary(client, "m2@example.com")
        trip = await add(client, owner, diary, "2026-01-30", "Trip", end="2026-02-02")

        jan, feb, march = [
            await month(client, owner, diary, m) for m in ("2026-01", "2026-02", "2026-03")
        ]

        assert [e["id"] for e in jan["entries"]] == [trip]
        assert [e["id"] for e in feb["entries"]] == [trip]
        assert march["entries"] == []
        # The arrows reach February; "Go to month" offers the month it began in.
        assert (jan["first_month"], jan["last_month"]) == ("2026-01", "2026-02")
        assert jan["months"] == ["2026-01"]

    async def test_the_first_and_last_day_of_a_month_belong_to_it(self, client):
        owner, diary = await make_shared_diary(client, "m3@example.com")
        a = await add(client, owner, diary, "2028-02-01")
        b = await add(client, owner, diary, "2028-02-29")
        await add(client, owner, diary, "2028-01-31")
        await add(client, owner, diary, "2028-03-01")
        got = await month(client, owner, diary, "2028-02")
        assert [e["id"] for e in got["entries"]] == [a, b]

    async def test_without_a_month_it_opens_on_the_newest_one_with_an_entry(self, client):
        owner, diary = await make_shared_diary(client, "m4@example.com")
        await add(client, owner, diary, "2024-07-04")
        await add(client, owner, diary, "2025-03-09")
        await add(client, owner, diary, "2025-03-10")
        got = await month(client, owner, diary)
        assert got["month"] == "2025-03"
        assert got["months"] == ["2024-07", "2025-03"]
        assert (got["first_month"], got["last_month"]) == ("2024-07", "2025-03")

    async def test_an_empty_diary_opens_on_this_month(self, client):
        owner, diary = await make_shared_diary(client, "m5@example.com")
        before = datetime.now(UTC)  # the diary's time zone, not this computer's
        got = await month(client, owner, diary)
        assert got["month"] in {f"{d:%Y-%m}" for d in (before, datetime.now(UTC))}
        assert got["entries"] == got["months"] == []
        assert got["first_month"] is got["last_month"] is None

    async def test_a_month_that_is_no_month_is_refused(self, client):
        owner, diary = await make_shared_diary(client, "m6@example.com")
        for bad in ("2026-13", "2026-00", "0000-01", "2026-1", "2026-03-01", "march", "٢٠٢٦-03"):
            r = await client.get(
                f"/v1/diaries/{diary}/entries/month", params={"month": bad}, headers=owner
            )
            assert r.status_code == 422, bad
        assert (await month(client, owner, diary, "9999-12"))["entries"] == []
        assert (await month(client, owner, diary, "0001-01"))["entries"] == []

    async def test_deleted_entries_and_other_diaries_are_left_out(self, client):
        owner, diary = await make_shared_diary(client, "m7@example.com", tier="family")
        gone = await add(client, owner, diary, "2026-05-05", "Gone")
        await client.delete(f"/v1/entries/{gone}", headers=owner)
        other = (
            await client.post(
                "/v1/diaries", json={"name": "Other", "timezone": "UTC"}, headers=owner
            )
        ).json()["id"]
        await add(client, owner, other, "2026-05-06", "Elsewhere")
        got = await month(client, owner, diary, "2026-05")
        assert got["entries"] == got["months"] == []


class TestWhoSeesWhat:
    async def test_a_viewer_cannot_tell_that_drafts_or_deleted_entries_exist(self, client):
        owner, diary = await make_shared_diary(client, "w1@example.com")
        viewer = await join(client, owner, diary, "w1v@example.com")
        await add(client, owner, diary, "2026-03-14", "Swings")
        asked = (None, "2026-02", "2026-03", "2026-04", "2027-01")
        before = [await month(client, viewer, diary, m) for m in asked]

        # Drafts earlier, in the same month, later, and across the edge; one in the trash.
        await add(client, owner, diary, "2025-01-01", "Secret", published=False)
        await add(client, owner, diary, "2026-03-14", "Secret", published=False)
        await add(client, owner, diary, "2026-02-27", "Secret", end="2027-01-03", published=False)
        gone = await add(client, owner, diary, "2026-04-01", "Secret")
        await client.delete(f"/v1/entries/{gone}", headers=owner)

        assert [await month(client, viewer, diary, m) for m in asked] == before
        assert before[0]["months"] == ["2026-03"]

    async def test_a_viewer_of_only_drafts_sees_an_empty_diary(self, client):
        owner, diary = await make_shared_diary(client, "w2@example.com")
        viewer = await join(client, owner, diary, "w2v@example.com")
        before = await month(client, viewer, diary)
        await add(client, owner, diary, "2020-06-01", "Secret", published=False)
        assert await month(client, viewer, diary) == before
        assert before["months"] == []

    async def test_an_editor_sees_drafts_until_the_owner_leaves_family(self, client):
        owner, diary = await make_shared_diary(client, "w3@example.com", tier="family")
        editor = await join(client, owner, diary, "w3e@example.com", role="editor")
        await add(client, owner, diary, "2026-03-14", "Draft", published=False)
        assert [e["status"] for e in (await month(client, editor, diary))["entries"]] == ["draft"]
        await set_tier("w3@example.com", "free")
        assert (await month(client, editor, diary, "2026-03"))["entries"] == []

    async def test_an_outsider_gets_a_404_and_nobody_a_401(self, client):
        owner, diary = await make_shared_diary(client, "w4@example.com")
        outsider = await register(client, "w4o@example.com")
        url = f"/v1/diaries/{diary}/entries/month"
        assert (await client.get(url, headers=outsider)).status_code == 404
        assert (await client.get(url)).status_code == 401
        await client.delete(f"/v1/diaries/{diary}", headers=owner)
        assert (await client.get(url, headers=owner)).status_code == 404
