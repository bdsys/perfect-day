"""Forgot password for an account its owner deleted, inside the 7 days: the restore email
goes again with a link of its own, under the password resets' limit. The page answers as
always (test_password_reset.py, tests/unit/test_forgot_answer.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.models import EmailOutbox, EmailToken, User
from app.services.email.outbox import send_one
from app.workers.email_tasks import _send_last_chances
from tests.integration.test_account_last_chance import DAY, HOUR, _age, _last_chances
from tests.integration.test_account_restore_link import (
    RESTORE,
    _deleted,
    _mails,
    _sign_in,
    _token,
    _use,
    _user,
)
from tests.integration.test_email_outbox import FakeSender
from tests.integration.test_password_reset import _forgot, _resets


async def _ask(client: AsyncClient, email: str) -> None:
    r = await _forgot(client, email)
    assert (r.status_code, r.json()) == (202, {"accepted": True})


async def _asked(client: AsyncClient, db, email: str) -> tuple[str, str]:
    """An account deleted a while ago whose owner just used Forgot password: the first
    email's token and the new one's."""
    _, first = await _deleted(client, db, email)
    await _age(db, email, 5 * DAY)
    await _ask(client, email)
    return first, _token((await _mails(db, email))[0])


async def test_the_restore_email_goes_again_with_a_new_link(client: AsyncClient, db_session):
    email = "fd-mail@example.com"
    first, again = await _asked(client, db_session, email)

    assert again != first
    new, old = await _mails(db_session, email)
    assert new.subject == old.subject == "Your Perfect Day account is set to be deleted"
    user = await _user(db_session, email)
    tokens = (
        await db_session.scalars(select(EmailToken).where(EmailToken.purpose == "restore"))
    ).all()
    assert [(t.used_at, t.expires_at) for t in tokens] == [(None, user.hard_delete_after)] * 2
    assert await _resets(db_session, email) == []
    assert user.deleted_at is not None  # asking restores nothing


@pytest.mark.parametrize("use_first", [True, False])
async def test_both_links_work_until_one_is_used(client: AsyncClient, db_session, use_first):
    email = "fd-both@example.com"
    first, again = await _asked(client, db_session, email)
    use, other = (first, again) if use_first else (again, first)

    assert (await _use(client, use)).status_code == 204
    assert (await _use(client, other)).status_code == 400
    # Restored: Forgot password resets the password again, as the email says it will.
    await _ask(client, email)
    assert len(await _resets(db_session, email)) == 1
    assert len(await _mails(db_session, email)) == 2


async def test_one_still_waiting_never_goes_after_a_restore(client: AsyncClient, db_session):
    email = "fd-waiting@example.com"
    await _asked(client, db_session, email)
    mail_id = (await _mails(db_session, email))[0].id
    assert (await client.post(RESTORE, headers=await _sign_in(client, email))).status_code == 204
    sender = FakeSender()

    await send_one(db_session, mail_id, sender, datetime.now(tz=UTC) + timedelta(minutes=1))

    assert sender.calls == []


async def test_resets_and_restore_emails_share_three_an_hour(client: AsyncClient, db_session):
    email = "fd-limit@example.com"
    await _deleted(client, db_session, email)  # its email is the first of the hour
    for _ in range(4):
        await _ask(client, email)
    assert len(await _mails(db_session, email)) == 3

    # Three resets, then the deletion: no room for a restore email either.
    await db_session.execute(
        update(EmailOutbox)
        .where(EmailOutbox.to_address == email)
        .values(kind="password_reset")
    )
    await db_session.commit()
    await _ask(client, email)
    assert await _mails(db_session, email) == []

    # An hour on, there is room again.
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=61))
    )
    await db_session.commit()
    await _ask(client, email)
    assert len(await _mails(db_session, email)) == 1


async def test_the_last_chance_email_still_goes(client: AsyncClient, db_session):
    """Asked for a link in the last two days: the one the day before still comes, once."""
    email = "fd-last@example.com"
    first, _ = await _asked(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)
    await _ask(client, email)
    again = _token((await _mails(db_session, email))[0])

    await _send_last_chances()
    await _send_last_chances()

    (mail,) = await _last_chances(db_session, email)
    last = _token(mail)
    # Asking after it leaves its link alone too.
    await _ask(client, email)
    unused = await db_session.scalar(
        select(func.count()).select_from(EmailToken).where(
            EmailToken.purpose == "restore", EmailToken.used_at.is_(None)
        )
    )
    assert unused == 5
    assert len({first, again, last}) == 3
    assert (await _use(client, last)).status_code == 204
    assert (await _use(client, first)).status_code == 400
    assert (await _use(client, again)).status_code == 400


@pytest.mark.parametrize(
    ("case", "values"),
    [
        ("unconfirmed", {"email_verified_at": None}),
        ("blocked", {"hard_delete_after": None}),  # what the admin's delete leaves
        ("past", {"hard_delete_after": datetime(2026, 1, 1, tzinfo=UTC)}),
        ("admin", {"is_admin": True}),
    ],
)
async def test_who_never_gets_one(client: AsyncClient, db_session, case, values):
    email = f"fd-{case}@example.com"
    await _deleted(client, db_session, email)
    await db_session.execute(update(User).where(User.email == email).values(**values))
    await db_session.commit()

    await _ask(client, email)

    assert len(await _mails(db_session, email)) == 1  # only the one from the deletion
    assert await _resets(db_session, email) == []
