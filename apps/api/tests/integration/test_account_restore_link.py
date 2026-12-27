"""The emailed restore link for a deleted account (row 49).

Deleting an account whose address is confirmed emails a link that undoes it during the 7
days. The link only restores: it never signs anyone in, works once, and stops with the
deadline. Restoring by signing in (test_account_grace.py) works as before.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.core.security import hash_token
from app.models import Diary, EmailOutbox, EmailToken, RefreshToken, User
from app.services.email.outbox import due_ids, send_one
from app.services.email.tokens import issue_token
from tests.integration.sharing_helpers import PASSWORD, accept, invite, register, set_name
from tests.integration.test_email_outbox import FakeSender

ACCOUNT = "/v1/auth/account"
RESTORE = "/v1/auth/account/restore"
RESTORE_LINK = "/v1/auth/account/restore-link"
LOGIN = "/v1/auth/login"
KIND = "account_restore"


def _code(r) -> str:
    return r.json()["detail"]["code"]


async def _user(db, email: str) -> User:
    db.expire_all()
    return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def _mails(db, email: str) -> list[EmailOutbox]:
    db.expire_all()
    rows = await db.execute(
        select(EmailOutbox)
        .where(EmailOutbox.to_address == email, EmailOutbox.kind == KIND)
        .order_by(EmailOutbox.created_at.desc())
    )
    return list(rows.scalars())


def _token(row: EmailOutbox) -> str:
    m = re.search(r"http://localhost:3000/restore/([A-Za-z0-9_-]+)\n", row.text_body or "")
    assert m, row.text_body
    return m.group(1)


async def _delete(client: AsyncClient, headers: dict) -> dict:
    r = await client.delete(ACCOUNT, headers=headers)
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return r.json()


async def _deleted(client: AsyncClient, db, email: str) -> tuple[dict, str]:
    """A confirmed account that was just deleted: its old headers and the emailed token."""
    headers = await register(client, email)
    await _delete(client, headers)
    return headers, _token((await _mails(db, email))[0])


async def _sign_in(client: AsyncClient, email: str) -> dict:
    r = await client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _use(client: AsyncClient, token: str):
    return await client.post(RESTORE_LINK, json={"token": token})


# ---------------------------------------------------------------------------
# The email
# ---------------------------------------------------------------------------


async def test_deleting_a_confirmed_account_emails_one_link(client: AsyncClient, db_session):
    email = "rl-mail@example.com"
    headers = await register(client, email)
    await set_name(email, "Private Person")
    await client.post(
        "/v1/diaries", json={"name": "Junipers diary", "timezone": "UTC"}, headers=headers
    )

    out = await _delete(client, headers)

    assert out["restore_link_emailed"] is True
    (mail,) = await _mails(db_session, email)
    raw = _token(mail)
    parts = (mail.subject, mail.text_body, mail.html_body)
    user = await _user(db_session, email)
    (row,) = (
        await db_session.scalars(
            select(EmailToken).where(EmailToken.user_id == user.id, EmailToken.purpose == "restore")
        )
    ).all()
    assert row.token_hash == hash_token(raw) and row.used_at is None
    assert row.expires_at == user.hard_delete_after  # stops with the grace period
    for part in parts:
        assert "Juniper" not in part and "Private Person" not in part


async def test_unconfirmed_address_gets_no_email(client: AsyncClient, db_session):
    """The address was never proven to be theirs: mailing it a link that undoes the
    deletion could hand that choice to a stranger."""
    email = "rl-unconfirmed@example.com"
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    out = await _delete(client, {"Authorization": f"Bearer {r.json()['access_token']}"})

    assert out["restore_link_emailed"] is False
    assert await _mails(db_session, email) == []
    assert (await client.post(RESTORE, headers=await _sign_in(client, email))).status_code == 204


async def test_google_only_account_gets_the_link(client: AsyncClient, db_session):
    email = "rl-google@example.com"
    info = {"sub": "g-rl", "email": email, "email_verified": True, "name": "G"}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "x"})
    out = await _delete(client, {"Authorization": f"Bearer {r.json()['access_token']}"})

    assert out["restore_link_emailed"] is True
    assert (await _use(client, _token((await _mails(db_session, email))[0]))).status_code == 204


async def test_at_most_three_emails_a_day(client: AsyncClient, db_session):
    email = "rl-cap@example.com"
    headers = await register(client, email)
    sent = []
    for _ in range(4):
        sent.append((await _delete(client, headers))["restore_link_emailed"])
        headers = await _sign_in(client, email)
        assert (await client.post(RESTORE, headers=headers)).status_code == 204
    assert sent == [True, True, True, False]
    assert len(await _mails(db_session, email)) == 3


# ---------------------------------------------------------------------------
# Sending while the account is deleted
# ---------------------------------------------------------------------------


async def test_the_email_goes_out_though_the_account_is_deleted(client: AsyncClient, db_session):
    await _deleted(client, db_session, "rl-send@example.com")
    (mail,) = await _mails(db_session, "rl-send@example.com")
    now = datetime.now(tz=UTC) + timedelta(seconds=5)
    assert mail.id in await due_ids(db_session, now)
    sender = FakeSender()

    await send_one(db_session, mail.id, sender, now)

    assert [c.to for c in sender.calls] == ["rl-send@example.com"]
    assert (await _mails(db_session, "rl-send@example.com"))[0].status == "sent"


async def test_a_late_email_is_skipped_after_the_deadline(client: AsyncClient, db_session):
    await _deleted(client, db_session, "rl-late@example.com")
    (mail,) = await _mails(db_session, "rl-late@example.com")
    sender = FakeSender()

    await send_one(db_session, mail.id, sender, datetime.now(tz=UTC) + timedelta(days=7, hours=1))

    (mail,) = await _mails(db_session, "rl-late@example.com")
    assert sender.calls == []
    assert (mail.status, mail.text_body, mail.html_body) == ("skipped", None, None)


async def test_restoring_drops_an_email_still_waiting(client: AsyncClient, db_session):
    """Deleted, restored and deleted again while mail was held up: only the newest goes."""
    email = "rl-waiting@example.com"
    await _deleted(client, db_session, email)
    headers = await _sign_in(client, email)
    assert (await client.post(RESTORE, headers=headers)).status_code == 204
    assert [m.status for m in await _mails(db_session, email)] == ["skipped"]

    await _delete(client, headers)

    assert [m.status for m in await _mails(db_session, email)] == ["pending", "skipped"]


# ---------------------------------------------------------------------------
# The link
# ---------------------------------------------------------------------------


async def test_link_restores_but_does_not_sign_in(client: AsyncClient, db_session):
    email = "rl-use@example.com"
    old_headers, raw = await _deleted(client, db_session, email)

    r = await _use(client, raw)

    assert r.status_code == 204, r.text
    assert r.content == b"" and "set-cookie" not in r.headers
    user = await _user(db_session, email)
    assert user.deleted_at is None and user.hard_delete_after is None
    # Nothing handed out before the deletion works again; signing in does.
    assert (await client.get("/v1/diaries", headers=old_headers)).status_code == 401
    live = await db_session.scalar(
        select(func.count())
        .select_from(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    )
    assert live == 0
    headers = await _sign_in(client, email)
    assert (await client.get("/v1/diaries", headers=headers)).status_code == 200


async def test_opening_the_link_changes_nothing(client: AsyncClient, db_session):
    """A mail scanner's GET must not restore."""
    email = "rl-get@example.com"
    _, raw = await _deleted(client, db_session, email)

    assert (await client.get(RESTORE_LINK, params={"token": raw})).status_code == 405

    assert (await _user(db_session, email)).deleted_at is not None
    assert (await _use(client, raw)).status_code == 204


async def test_link_restore_clears_handover_choices(client: AsyncClient, db_session):
    owner = await register(client, "rl-owner@example.com")
    member = await register(client, "rl-member@example.com")
    await set_name("rl-owner@example.com", "Owner")
    diary = (
        await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=owner)
    ).json()
    inv = await invite(client, owner, diary["id"], "rl-member@example.com")
    await accept(client, member, inv["token"])
    member_id = str((await _user(db_session, "rl-member@example.com")).id)
    r = await client.request(
        "DELETE", ACCOUNT, headers=owner, json={"handovers": {diary["id"]: member_id}}
    )
    assert r.json()["handovers"] == {diary["id"]: member_id}

    raw = _token((await _mails(db_session, "rl-owner@example.com"))[0])
    assert (await _use(client, raw)).status_code == 204

    db_session.expire_all()
    left = await db_session.scalar(
        select(func.count()).select_from(Diary).where(Diary.handover_to_user_id.is_not(None))
    )
    assert left == 0


async def test_link_works_once_even_at_the_same_moment(client: AsyncClient, db_session):
    _, raw = await _deleted(client, db_session, "rl-once@example.com")

    both = await asyncio.gather(_use(client, raw), _use(client, raw))

    assert sorted(r.status_code for r in both) == [204, 400]
    third = await _use(client, raw)
    assert (third.status_code, _code(third)) == (400, "token_invalid")


async def test_unknown_link_is_refused(client: AsyncClient):
    r = await _use(client, "nope")
    assert (r.status_code, _code(r)) == (400, "token_invalid")


async def test_signing_in_to_restore_ends_the_link(client: AsyncClient, db_session):
    email = "rl-signin@example.com"
    _, raw = await _deleted(client, db_session, email)
    headers = await _sign_in(client, email)
    assert (await client.post(RESTORE, headers=headers)).status_code == 204

    assert (await _use(client, raw)).status_code == 400
    # Not signed out by a dead link either.
    assert (await client.get("/v1/diaries", headers=headers)).status_code == 200


async def test_deleted_again_only_the_new_link_works(client: AsyncClient, db_session):
    email = "rl-again@example.com"
    _, first = await _deleted(client, db_session, email)
    assert (await _use(client, first)).status_code == 204
    await _delete(client, await _sign_in(client, email))
    second = _token((await _mails(db_session, email))[0])
    assert second != first

    assert (await _use(client, first)).status_code == 400
    assert (await _user(db_session, email)).deleted_at is not None
    assert (await _use(client, second)).status_code == 204


async def test_link_is_refused_after_the_deadline(client: AsyncClient, db_session):
    """The account's own deadline decides, even if the token has time left."""
    email = "rl-past@example.com"
    _, raw = await _deleted(client, db_session, email)
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User).where(User.email == email).values(hard_delete_after=now - timedelta(seconds=1))
    )
    await db_session.commit()

    r = await _use(client, raw)

    assert (r.status_code, _code(r)) == (400, "token_invalid")
    assert (await _user(db_session, email)).deleted_at is not None


async def test_expired_token_is_refused(client: AsyncClient, db_session):
    email = "rl-expired@example.com"
    _, raw = await _deleted(client, db_session, email)
    await db_session.execute(
        update(EmailToken)
        .where(EmailToken.token_hash == hash_token(raw))
        .values(expires_at=datetime.now(tz=UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    assert (await _use(client, raw)).status_code == 400
    assert (await _user(db_session, email)).deleted_at is not None


async def test_link_does_not_undo_an_admin_block(client: AsyncClient, db_session):
    email = "rl-blocked@example.com"
    _, raw = await _deleted(client, db_session, email)
    await db_session.execute(update(User).where(User.email == email).values(hard_delete_after=None))
    await db_session.commit()

    assert (await _use(client, raw)).status_code == 400
    assert (await _user(db_session, email)).deleted_at is not None


async def test_each_kind_of_link_does_only_its_own_job(client: AsyncClient, db_session):
    email = "rl-purpose@example.com"
    _, raw = await _deleted(client, db_session, email)
    reset = await issue_token(
        db_session, await _user(db_session, email), "reset", datetime.now(tz=UTC)
    )
    await db_session.commit()

    assert (await _use(client, reset)).status_code == 400
    as_reset = await client.post(
        "/v1/auth/password/reset", json={"token": raw, "password": "A-new-password-9"}
    )
    as_confirm = await client.post("/v1/auth/email/confirm", json={"token": raw})
    assert (as_reset.status_code, as_confirm.status_code) == (400, 400)
    assert (await _use(client, raw)).status_code == 204


async def test_hard_delete_removes_the_token_and_the_email(client: AsyncClient, db_session):
    from app.workers.hard_delete import hard_delete_user

    email = "rl-gone@example.com"
    _, raw = await _deleted(client, db_session, email)
    user_id = (await _user(db_session, email)).id
    await db_session.execute(
        update(User)
        .where(User.id == user_id)
        .values(hard_delete_after=datetime.now(tz=UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    await hard_delete_user(user_id)

    db_session.expire_all()
    for model in (EmailToken, EmailOutbox):
        left = await db_session.scalar(
            select(func.count()).select_from(model).where(model.user_id == user_id)
        )
        assert left == 0
    assert (await _use(client, raw)).status_code == 400
