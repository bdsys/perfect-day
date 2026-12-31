""" "Download my data" from the page to the file (row 159)."""

from __future__ import annotations

import io
import json
import struct
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from types import MethodType
from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from sqlalchemy import select, update

from app.core.dependencies import get_redis
from app.core.security import hash_password
from app.middleware.rate_limit import limiter
from app.models import AuditLog, EmailOutbox, SocialIdentity, User
from app.services import signed_in_again, zip_stream
from tests.fixtures.factories import make_entry_photo
from tests.integration.photo_helpers import another, jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import auth, make_family

pytestmark = pytest.mark.usefixtures("photos_bucket")
DATA = {"kind": "data"}
RIGHT = "Right-1234"  # noqa: S105
TOKEN = "from-google"  # noqa: S105


@pytest.fixture
async def f(db_session):
    f = await make_family(db_session)
    f.owner.email_verified_at = datetime.now(UTC)
    await db_session.commit()
    return f


async def _page(client, who, **params):
    return await client.get("/v1/export", headers=auth(who), params=params)


async def _ticket(client, who, part, proof=None, **choices):
    proof = await signed_in_again.make(who) if proof is None else proof
    body = {"part": part, "choices": choices, "proof": proof}
    return await client.post("/v1/export/ticket", json=body, headers=auth(who))


async def _again(client, who, **what):
    return await client.post("/v1/export/sign-in-again", json=what, headers=auth(who))


def _google(sub: str):
    info = {"sub": sub, "email": "x@example.com", "email_verified": True}
    return patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info)


async def _file(client, ticket: str):
    return await client.post("/v1/export/file", data={"ticket": ticket})


async def _zip(client, who, part, **choices) -> tuple[zipfile.ZipFile, str]:
    r = await _ticket(client, who, part, **choices)
    assert r.status_code == 200, r.text
    r = await _file(client, r.json()["ticket"])
    assert (r.status_code, r.headers["content-type"]) == (200, "application/zip"), r.text
    assert r.headers["cache-control"] == "private, no-store"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    return z, r.headers["content-disposition"]


async def _add_photo(client, db, who, entry=None) -> bytes:
    body = another(jpeg_with_exif())
    pid = await upload_photo(client, auth(who), body)
    if entry is not None:
        from app.models import Photo

        await make_entry_photo(db, entry=entry, photo=await db.get(Photo, uuid.UUID(pid)))
        await db.commit()
    return body


def _why(r) -> str:
    return f"{r.status_code} {r.json()['detail']['code']}"


async def test_the_data_and_the_photos(client, db_session, f):
    own = await _add_photo(client, db_session, f.owner, f.entry)
    hers = await _add_photo(client, db_session, f.mary, f.entry)
    page = (await _page(client, f.owner)).json()
    assert page["deletes_on"] is None
    (diary,) = page["diaries"]
    assert (diary["name"], diary["entries"], diary["photos"]) == ("Nora's Diary", 1, 2)

    z, _ = await _zip(client, f.owner, DATA, diary_ids=[diary["id"]], as_csv=True)
    assert {"Read me.txt", "data.json", "csv/entries.csv"} <= set(z.namelist())
    data = json.loads(z.read("data.json"))
    assert data["diaries"][0]["entries"][0]["title"] == "Swings at Maple Park"

    photos, said = await _zip(client, f.owner, diary["files"][0]["part"])
    assert 'filename="Nora\'s Diary.zip"' in said
    names = {p["file"]: p["yours"] for p in data["photos"]}
    page, *pictures = photos.namelist()
    assert page == "Open this.html" and b"Swings at Maple Park" in photos.read(page)
    assert set(pictures) == {f"photos/{n}" for n in names}
    got = {names[n.removeprefix("photos/")]: photos.read(n) for n in pictures}
    assert got[True] == own
    assert got[False] != hers and b"Exif" not in got[False]


async def test_only_what_was_asked(client, f):
    z, _ = await _zip(client, f.owner, DATA, as_json=False, as_csv=True, account=False)
    assert "data.json" not in z.namelist() and "csv/entries.csv" in z.namelist()
    z, _ = await _zip(client, f.owner, DATA)
    assert not any(n.startswith("csv/") for n in z.namelist())
    r = await _ticket(client, f.owner, DATA, as_json=False, as_csv=False)
    assert r.status_code == 422


@pytest.mark.parametrize("name", ['🦄 Zoë/"1"\r\nX: y', "x" * 200, "日記"])
async def test_a_diary_with_a_difficult_name(client, db_session, f, name):
    f.diary.name = name
    await db_session.commit()
    await _add_photo(client, db_session, f.owner, f.entry)
    part = (await _page(client, f.owner)).json()["diaries"][0]["files"][0]["part"]
    _, said = await _zip(client, f.owner, part)
    assert said.isascii() and said.startswith("attachment; filename=") and ".zip" in said
    assert "filename*=UTF-8''" in said


async def test_not_somebody_elses_diary(client, db_session, f):
    await _add_photo(client, db_session, f.owner, f.entry)
    part = (await _page(client, f.owner)).json()["diaries"][0]["files"][0]["part"]
    for who in (f.mary, f.eve):
        assert _why(await _ticket(client, who, part)) == "404 not_found"
        assert (await _page(client, who)).json()["diaries"] == []


async def test_while_the_account_is_being_closed(client, db_session, f):
    deadline = datetime.now(UTC) + timedelta(days=7)
    f.owner.deleted_at, f.owner.hard_delete_after = datetime.now(UTC), deadline
    await db_session.commit()
    page = (await _page(client, f.owner)).json()
    assert datetime.fromisoformat(page["deletes_on"]) == deadline
    z, _ = await _zip(client, f.owner, DATA, diary_ids=[page["diaries"][0]["id"]])
    assert json.loads(z.read("data.json"))["diaries"]
    user = await db_session.get(User, f.owner.id, populate_existing=True)
    assert (user.hard_delete_after, user.deleted_at is None) == (deadline, False)
    # Nothing else has opened.
    assert (await client.get("/v1/diaries", headers=auth(f.owner))).status_code == 403
    ticket = (await _ticket(client, f.owner, DATA)).json()["ticket"]
    user.hard_delete_after = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    assert (await _page(client, f.owner)).status_code == 401
    assert _why(await _file(client, ticket)) == "410 download_expired"


async def test_deleted_in_the_admin_panel(client, db_session, f):
    f.owner.deleted_at = datetime.now(UTC)
    f.owner.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    f.owner.deleted_by_admin = True
    await db_session.commit()
    assert (await _page(client, f.owner)).status_code == 401
    assert (await _ticket(client, f.owner, DATA)).status_code == 401


async def test_before_agreeing_to_the_terms(client, db_session, f):
    f.owner.ai_agreed_at = f.owner.agreed_change = f.owner.ai_agreement_version = None
    await db_session.commit()
    assert (await client.get("/v1/diaries", headers=auth(f.owner))).status_code == 403
    assert (await _page(client, f.owner)).status_code == 200
    await _zip(client, f.owner, DATA)


async def test_a_ticket_works_once_and_not_after_signing_out_everywhere(client, f):
    ticket = (await _ticket(client, f.owner, DATA)).json()["ticket"]
    assert (await _file(client, ticket)).status_code == 200
    assert _why(await _file(client, ticket)) == "410 download_expired"
    ticket = (await _ticket(client, f.owner, DATA)).json()["ticket"]
    assert (await client.post("/v1/auth/logout-all", headers=auth(f.owner))).status_code == 204
    assert _why(await _file(client, ticket)) == "410 download_expired"


async def test_one_at_a_time_and_two_for_everybody(client, f):
    turn = await zip_stream.take_turn(f.owner.id)
    assert _why(await _ticket(client, f.owner, DATA)) == "409 download_running"
    await zip_stream.end_turn(turn)
    ticket = (await _ticket(client, f.owner, DATA)).json()["ticket"]
    others = [await zip_stream.take_turn(uuid.uuid4(), shared=2) for _ in range(2)]
    assert None not in others
    assert _why(await _ticket(client, f.owner, DATA)) == "409 exports_busy"
    assert _why(await _file(client, ticket)) == "409 exports_busy"
    for other in others:
        await zip_stream.end_turn(other)
    # Photos from the Photos page aren't held up by it.
    assert not await zip_stream.is_running(f.owner.id)


async def test_one_email_a_day_that_says_nothing_private(client, db_session, f):
    async def emails(who):
        return list(
            await db_session.scalars(
                select(EmailOutbox).where(
                    EmailOutbox.user_id == who.id, EmailOutbox.kind == "data_downloaded"
                )
            )
        )

    await _zip(client, f.owner, DATA, diary_ids=[str(f.diary.id)])
    await _zip(client, f.owner, DATA)
    (mail,) = await emails(f.owner)
    assert mail.to_address == f.owner.email
    assert "Nora" not in mail.text_body and "Swings" not in mail.text_body
    await db_session.execute(
        update(EmailOutbox)
        .where(EmailOutbox.id == mail.id)
        .values(created_at=datetime.now(UTC) - timedelta(hours=25))
    )
    await db_session.commit()
    await _zip(client, f.owner, DATA)
    assert len(await emails(f.owner)) == 2
    await _zip(client, f.mary, DATA)  # her address isn't confirmed
    assert await emails(f.mary) == []


async def test_a_record_without_what_was_chosen(client, db_session, f):
    await _zip(client, f.owner, DATA, diary_ids=[str(f.diary.id)])
    (row,) = await db_session.scalars(select(AuditLog).where(AuditLog.action == "data.export"))
    assert (row.user_id, row.target_type, row.target_id, row.meta) == (f.owner.id, None, None, None)


async def test_the_profile_picture(client, f):
    r = await client.put(
        "/v1/auth/me/avatar",
        content=jpeg_with_exif(),
        headers={**auth(f.owner), "Content-Type": "image/jpeg"},
    )
    assert r.status_code == 200, r.text
    z, _ = await _zip(client, f.owner, DATA)
    assert z.read("Profile picture.jpg")[:2] == b"\xff\xd8"
    z, _ = await _zip(client, f.owner, DATA, account=False)
    assert "Profile picture.jpg" not in z.namelist()


async def test_the_password_again_opens_the_downloads(client, db_session, f):
    f.owner.password_hash = hash_password(RIGHT)
    await db_session.commit()
    assert (await _page(client, f.owner)).json()["sign_in_with"] == "password"
    assert _why(await _again(client, f.owner, password=RIGHT + "x")) == "403 wrong_password"
    r = await _again(client, f.owner, password=RIGHT)
    assert r.status_code == 200, r.text
    proof = r.json()["proof"]
    for _ in range(2):  # several files, one sign-in
        assert (await _ticket(client, f.owner, DATA, proof=proof)).status_code == 200


async def test_no_ticket_without_signing_in_again(client, f):
    hers = await signed_in_again.make(f.mary)
    for proof in ("", "made up", hers):
        assert _why(await _ticket(client, f.owner, DATA, proof=proof)) == "403 sign_in_again"
    r = await client.post("/v1/export/ticket", json={"part": DATA}, headers=auth(f.owner))
    assert _why(r) == "403 sign_in_again"


async def test_signing_in_again_runs_out(client, f):
    proof = await signed_in_again.make(f.owner)
    assert 0 < await get_redis().ttl(signed_in_again._key(proof)) <= 15 * 60
    assert proof not in signed_in_again._key(proof)
    assert await signed_in_again.holds(f.owner, proof)
    f.owner.session_version += 1  # signed out everywhere
    assert not await signed_in_again.holds(f.owner, proof)


async def test_with_google_when_there_is_no_password(client, db_session, f):
    f.owner.password_hash = None
    db_session.add(SocialIdentity(user_id=f.owner.id, provider="google", provider_user_id="own"))
    db_session.add(SocialIdentity(user_id=f.mary.id, provider="google", provider_user_id="hers"))
    await db_session.commit()
    assert (await _page(client, f.owner)).json()["sign_in_with"] == "google"
    for sub in ("hers", "nobody"):
        with _google(sub):
            r = await _again(client, f.owner, id_token=TOKEN)
        assert _why(r) == "403 other_google_account"
    with _google("own"):
        r = await _again(client, f.owner, id_token=TOKEN)
    assert (await _ticket(client, f.owner, DATA, proof=r.json()["proof"])).status_code == 200
    with patch(
        "app.routers.v1.auth.google_id_token.verify_oauth2_token", side_effect=ValueError("bad")
    ):
        assert _why(await _again(client, f.owner, id_token=TOKEN)) == "403 google_failed"
    assert _why(await _again(client, f.owner, password="")) == "403 wrong_password"


async def test_google_does_not_stand_in_for_a_password(client, db_session, f):
    """A computer that is signed in to Google would open it with one click."""
    f.owner.password_hash = hash_password(RIGHT)
    db_session.add(SocialIdentity(user_id=f.owner.id, provider="google", provider_user_id="own"))
    await db_session.commit()
    with _google("own"):
        assert _why(await _again(client, f.owner, id_token=TOKEN)) == "403 wrong_password"


async def test_signing_in_again_while_the_account_is_being_closed(client, db_session, f):
    f.owner.password_hash = hash_password(RIGHT)
    f.owner.deleted_at = datetime.now(UTC)
    f.owner.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    await db_session.commit()
    proof = (await _again(client, f.owner, password=RIGHT)).json()["proof"]
    assert (await _ticket(client, f.owner, DATA, proof=proof)).status_code == 200


async def test_passwords_cannot_be_guessed_here(client, f, monkeypatch):
    real = MethodType(type(limiter)._check_request_limit, limiter)
    monkeypatch.setattr(limiter, "_check_request_limit", real)  # the client fixture stubs it
    limiter.reset()
    seen = [(await _again(client, f.owner, password=f"No-{n}")).status_code for n in range(11)]
    limiter.reset()
    assert seen == [403] * 10 + [429]


@pytest.mark.parametrize(
    "wrong", [EndpointConnectionError(endpoint_url="http://store"), struct.error("cut off")]
)
async def test_a_picture_that_cannot_be_read_does_not_stop_the_words(
    client, db_session, f, monkeypatch, wrong
):
    f.owner.avatar_s3_key, f.owner.avatar_dek_ciphertext = "a", b"b"
    await db_session.commit()

    def fail(*_):
        raise wrong

    monkeypatch.setattr("app.routers.v1.export.load_avatar", fail)
    z, _ = await _zip(client, f.owner, DATA, diary_ids=[str(f.diary.id)])
    assert {"data.json", "Profile picture left out.txt"} <= set(z.namelist())


async def test_the_read_me_names_what_is_left_behind(client, f):
    z, _ = await _zip(client, f.owner, DATA)
    said = z.read("Read me.txt").decode("utf-8-sig")
    assert "Photo inbox" in said and "in other people's diaries" in said
