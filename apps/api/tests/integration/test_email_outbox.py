"""The email outbox and its sending worker (row 127). A fake Sender stands in for Resend."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import structlog
from sqlalchemy import delete, func, select
from structlog.testing import capture_logs

from app.core.config import get_settings
from app.models import EmailDailySends, EmailOutbox, User
from app.services.email.outbox import (
    due_ids,
    enqueue,
    hold_pending,
    next_delay,
    prune,
    send_one,
    sent_today,
)
from app.services.email.sender import OutgoingEmail, SendError
from app.services.email.templates import Rendered

NOW = datetime(2026, 12, 20, 15, 30, tzinfo=UTC)
R = Rendered(subject="Subject", text="Text", html="<p>Html</p>")


class FakeSender:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[OutgoingEmail] = []

    async def send(self, msg: OutgoingEmail) -> str:
        self.calls.append(msg)
        outcome = self.outcomes.pop(0) if self.outcomes else "prov-1"
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _row(db, user, kind="confirm_email", **cols) -> EmailOutbox:
    row = await enqueue(db, user_id=user.id, to=user.email, kind=kind, rendered=R)
    for k, v in cols.items():
        setattr(row, k, v)
    await db.commit()
    return row


async def test_send_marks_sent_with_provider_id(db_session, make_user):
    u = await make_user()
    row = await _row(db_session, u, next_attempt_at=NOW)
    sender = FakeSender("prov-42")

    await send_one(db_session, row.id, sender, NOW)

    await db_session.refresh(row)
    assert (row.status, row.provider_id, row.sent_at) == ("sent", "prov-42", NOW)
    assert sender.calls[0].to == u.email
    assert sender.calls[0].text == "Text"


async def test_retryable_error_backs_off(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert row.status == "pending"
    assert row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(minutes=1)
    assert row.last_error == "503:x"


async def test_fifth_failure_marks_failed(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW, attempts=4)

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.attempts, row.last_error) == ("failed", 5, "503:x")
    assert row.next_attempt_at == NOW  # when it gave up, for the admin card's log link


async def test_permanent_error_marks_failed(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("422:bad", retryable=False)), NOW)

    await db_session.refresh(row)
    assert row.status == "failed"


@pytest.mark.parametrize(
    ("err", "attempts", "gave_up"),
    [
        (SendError("503:x", retryable=True), 0, False),
        (SendError("503:x", retryable=True), 4, True),
        (SendError("422:bad", retryable=False), 0, True),
        (RuntimeError("to mom@example.com"), 0, False),
    ],
)
async def test_a_failed_try_is_logged_without_the_address(
    db_session, make_user, err, attempts, gave_up
):
    # The admin card links the latest failure to these lines on the Logs page.
    row = await _row(db_session, await make_user(), next_attempt_at=NOW, attempts=attempts)

    with capture_logs() as logs, patch("app.services.email.outbox.log", structlog.get_logger()):
        await send_one(db_session, row.id, FakeSender(err), NOW)

    await db_session.refresh(row)
    lines = [e for e in logs if e["event"] == "email_send_failed"]
    assert lines == [
        {
            "event": "email_send_failed",
            "log_level": "warning",
            "outbox_id": str(row.id),
            "kind": row.kind,
            "code": row.last_error,
            "attempts": attempts + 1,
            "gave_up": gave_up,
        }
    ]
    assert "@" not in repr(logs)


async def test_a_resend_limit_is_not_logged_as_a_failure(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)
    err = SendError("429:daily_quota_exceeded", retryable=True, limit="daily")

    with capture_logs() as logs, patch("app.services.email.outbox.log", structlog.get_logger()):
        await send_one(db_session, row.id, FakeSender(err), NOW)

    assert [e for e in logs if e["event"] == "email_send_failed"] == []


@pytest.mark.parametrize(
    ("limit", "retry_after", "expected"),
    [
        ("rate", 3.0, NOW + timedelta(seconds=3)),
        ("rate", None, NOW + timedelta(seconds=1)),
        ("rate", 0.0, NOW + timedelta(seconds=1)),
        ("rate", 500.0, NOW + timedelta(seconds=60)),
        ("daily", None, datetime(2026, 12, 21, 0, 0, tzinfo=UTC)),
        ("monthly", None, datetime(2026, 12, 21, 0, 0, tzinfo=UTC)),
    ],
)
async def test_a_resend_limit_waits_without_counting(
    db_session, make_user, limit, retry_after, expected
):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)
    err = SendError(f"429:{limit}", retryable=True, limit=limit, retry_after=retry_after)

    hit = await send_one(db_session, row.id, FakeSender(err), NOW)

    await db_session.refresh(row)
    assert hit == limit
    assert row.status == "pending"
    assert row.attempts == 0
    assert row.next_attempt_at == expected
    assert row.last_error == f"429:{limit}"


async def test_send_one_returns_none_when_no_limit_was_hit(db_session, make_user):
    u = await make_user()
    sent = await _row(db_session, u, next_attempt_at=NOW)
    failed = await _row(db_session, u, next_attempt_at=NOW)
    sent_id, failed_id = sent.id, failed.id

    assert await send_one(db_session, sent_id, FakeSender("prov-1"), NOW) is None
    err = SendError("503:x", retryable=True)
    assert await send_one(db_session, failed_id, FakeSender(err), NOW) is None


async def test_hold_pending_moves_due_mail_to_the_given_time(db_session, make_user):
    u = await make_user()
    due = await _row(db_session, u, next_attempt_at=NOW - timedelta(minutes=5))
    soon = await _row(db_session, u, next_attempt_at=NOW + timedelta(hours=2))
    later = await _row(db_session, u, next_attempt_at=NOW + timedelta(days=2))
    done = await _row(db_session, u, next_attempt_at=NOW, status="sent")
    ids = (due.id, soon.id, later.id, done.id)
    midnight = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)

    await hold_pending(db_session, midnight)

    db_session.expire_all()
    due_at, soon_at, later_at, done_at = [
        (await db_session.get(EmailOutbox, i)).next_attempt_at for i in ids
    ]
    assert (due_at, soon_at) == (midnight, midnight)
    assert later_at == NOW + timedelta(days=2)
    assert done_at == NOW


async def test_unexpected_error_from_the_sender_backs_off(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(RuntimeError("boom")), NOW)

    await db_session.refresh(row)
    assert (row.status, row.attempts) == ("pending", 1)
    assert row.next_attempt_at == NOW + timedelta(minutes=1)
    assert row.last_error == "error:RuntimeError"  # the type only, never the message


async def test_unexpected_error_fails_after_the_last_retry(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW, attempts=4)

    await send_one(db_session, row.id, FakeSender(RuntimeError("boom")), NOW)

    await db_session.refresh(row)
    assert (row.status, row.attempts) == ("failed", 5)


async def test_roundup_keeps_trying_every_2_hours_for_a_day(db_session, make_user):
    row = await _row(
        db_session,
        await make_user(),
        kind="weekly_roundup",
        next_attempt_at=NOW,
        attempts=4,
        created_at=NOW - timedelta(hours=3),
    )

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.attempts) == ("pending", 5)
    assert row.next_attempt_at == NOW + timedelta(hours=2)


async def test_roundup_fails_once_a_day_has_passed(db_session, make_user):
    row = await _row(
        db_session,
        await make_user(),
        kind="weekly_roundup",
        next_attempt_at=NOW,
        attempts=9,
        created_at=NOW - timedelta(hours=23),
    )

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert row.status == "failed"  # a retry at NOW + 2 h would be past the day


async def test_roundup_with_a_permanent_error_fails_at_once(db_session, make_user):
    row = await _row(db_session, await make_user(), kind="weekly_roundup", next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("422:bad", retryable=False)), NOW)

    await db_session.refresh(row)
    assert row.status == "failed"


async def test_account_email_still_fails_after_the_4th_retry(db_session, make_user):
    row = await _row(
        db_session,
        await make_user(),
        kind="password_reset",
        next_attempt_at=NOW,
        attempts=4,
        created_at=NOW - timedelta(hours=3),
    )

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert row.status == "failed"


async def test_retry_reuses_idempotency_key(db_session, make_user):
    row = await _row(db_session, await make_user(), next_attempt_at=NOW)
    sender = FakeSender(SendError("network", retryable=True), "prov-1")

    await send_one(db_session, row.id, sender, NOW)
    await send_one(db_session, row.id, sender, NOW + timedelta(minutes=2))

    assert len(sender.calls) == 2
    assert sender.calls[0].idempotency_key == sender.calls[1].idempotency_key == str(row.id)


async def test_not_due_or_not_pending_is_skipped(db_session, make_user):
    u = await make_user()
    later = await _row(db_session, u, next_attempt_at=NOW + timedelta(minutes=5))
    done = await _row(db_session, u, next_attempt_at=NOW, status="sent")
    later_id, done_id = later.id, done.id
    sender = FakeSender()

    await send_one(db_session, later_id, sender, NOW)
    await send_one(db_session, done_id, sender, NOW)

    assert sender.calls == []


async def test_account_emails_before_roundups(db_session, make_user):
    u = await make_user()
    roundup = await _row(
        db_session, u, kind="weekly_roundup", next_attempt_at=NOW - timedelta(hours=2)
    )
    reset = await _row(db_session, u, kind="password_reset", next_attempt_at=NOW - timedelta(1))
    confirm = await _row(db_session, u, next_attempt_at=NOW - timedelta(minutes=1))
    await _row(db_session, u, next_attempt_at=NOW + timedelta(hours=1))  # not due

    assert await due_ids(db_session, NOW) == [reset.id, confirm.id, roundup.id]


async def _sent_on(db, day, n: int) -> None:
    db.add(EmailDailySends(day=day, sent=n))
    await db.commit()


async def test_daily_cap_holds_roundups_not_account_emails(db_session, make_user):
    u = await make_user()
    await _sent_on(db_session, NOW.date(), 91)
    assert await sent_today(db_session, NOW) == 91
    roundup = await _row(db_session, u, kind="weekly_roundup", next_attempt_at=NOW)
    confirm = await _row(db_session, u, next_attempt_at=NOW)

    assert await due_ids(db_session, NOW) == [confirm.id]
    assert roundup.id not in await due_ids(db_session, NOW)


async def test_send_one_holds_roundup_past_cap(db_session, make_user):
    u = await make_user()
    await _sent_on(db_session, NOW.date(), 90)
    roundup = await _row(db_session, u, kind="weekly_roundup", next_attempt_at=NOW)
    confirm = await _row(db_session, u, next_attempt_at=NOW)
    roundup_id, confirm_id = roundup.id, confirm.id
    sender = FakeSender("prov-9")

    await send_one(db_session, roundup_id, sender, NOW)
    assert sender.calls == []
    held = await db_session.get(EmailOutbox, roundup_id)
    assert held.status == "pending"
    assert held.attempts == 0
    assert held.next_attempt_at == datetime(2026, 12, 21, 0, 0, tzinfo=UTC)

    await send_one(db_session, confirm_id, sender, NOW)
    assert len(sender.calls) == 1


async def test_sent_yesterday_does_not_count_today(db_session):
    await _sent_on(db_session, NOW.date() - timedelta(days=1), 5)

    assert await sent_today(db_session, NOW) == 0


async def test_each_send_counts_on_its_utc_day(db_session, make_user):
    u = await make_user()
    first = await _row(db_session, u, next_attempt_at=NOW)
    second = await _row(db_session, u, next_attempt_at=NOW)
    first_id, second_id = first.id, second.id

    await send_one(db_session, first_id, FakeSender("prov-1"), NOW)
    await send_one(db_session, second_id, FakeSender("prov-2"), NOW)

    assert await sent_today(db_session, NOW) == 2
    assert await sent_today(db_session, NOW + timedelta(days=1)) == 0


async def test_failed_and_skipped_mail_does_not_count(db_session, make_user):
    u = await make_user()
    failed = await _row(db_session, u, next_attempt_at=NOW)
    held = await _row(db_session, u, kind="weekly_roundup", next_attempt_at=NOW)
    failed_id, held_id = failed.id, held.id
    u.notify_roundup = False
    await db_session.commit()

    err = SendError("422:bad", retryable=False)
    await send_one(db_session, failed_id, FakeSender(err), NOW)
    await send_one(db_session, held_id, FakeSender("prov-1"), NOW)  # turned off: skipped

    assert await sent_today(db_session, NOW) == 0


async def test_deleting_the_account_keeps_todays_count(db_session, make_user):
    u = await make_user()
    row = await _row(db_session, u, next_attempt_at=NOW)
    await send_one(db_session, row.id, FakeSender("prov-1"), NOW)

    await db_session.execute(delete(User).where(User.id == u.id))
    await db_session.commit()

    assert await sent_today(db_session, NOW) == 1


async def test_rolled_back_transaction_sends_nothing(db_session, make_user):
    u = await make_user()
    await enqueue(db_session, user_id=u.id, to=u.email, kind="confirm_email", rendered=R)
    await db_session.rollback()

    assert await due_ids(db_session, datetime.now(UTC) + timedelta(minutes=1)) == []
    count = (await db_session.execute(select(func.count()).select_from(EmailOutbox))).scalar_one()
    assert count == 0


async def test_prune_clears_bodies_after_7_days_and_rows_after_30(db_session, make_user):
    u = await make_user()
    old_sent = await _row(db_session, u, status="sent", sent_at=NOW - timedelta(days=8))
    new_sent = await _row(db_session, u, status="sent", sent_at=NOW - timedelta(days=6))
    pending = await _row(db_session, u, created_at=NOW - timedelta(days=3))
    ancient = await _row(db_session, u, status="failed", created_at=NOW - timedelta(days=31))
    ids = (old_sent.id, new_sent.id, pending.id, ancient.id)

    await prune(db_session, NOW)

    db_session.expire_all()
    old_id, new_id, pending_id, ancient_id = ids
    assert (await db_session.get(EmailOutbox, old_id)).text_body is None
    assert (await db_session.get(EmailOutbox, old_id)).html_body is None
    assert (await db_session.get(EmailOutbox, new_id)).text_body == "Text"
    assert (await db_session.get(EmailOutbox, pending_id)).text_body == "Text"
    assert await db_session.get(EmailOutbox, ancient_id) is None


async def test_prune_drops_day_counts_after_30_days(db_session):
    await _sent_on(db_session, NOW.date() - timedelta(days=31), 4)
    await _sent_on(db_session, NOW.date() - timedelta(days=29), 6)

    await prune(db_session, NOW)

    db_session.expire_all()
    days = (await db_session.execute(select(EmailDailySends.day))).scalars().all()
    assert days == [NOW.date() - timedelta(days=29)]


async def test_account_delete_removes_outbox_rows(db_session, make_user):
    u = await make_user()
    await _row(db_session, u)

    await db_session.execute(delete(User).where(User.id == u.id))
    await db_session.commit()

    count = (await db_session.execute(select(func.count()).select_from(EmailOutbox))).scalar_one()
    assert count == 0


def _with_resend_key(monkeypatch) -> None:
    """Settings as production has them: a Resend key, so the real sender is in use."""
    from app.core.config import get_settings

    monkeypatch.setenv("RESEND_API_KEY", "re_test_not_real")
    get_settings.cache_clear()
    assert get_settings().resend_api_key


async def test_sent_link_emails_lose_bodies_with_resend_key(db_session, make_user, monkeypatch):
    """Rulings R8/R13: a sent confirm or reset email's link must not sit in the table."""
    _with_resend_key(monkeypatch)
    u = await make_user()
    confirm = await _row(db_session, u, kind="confirm_email", next_attempt_at=NOW)
    reset = await _row(db_session, u, kind="password_reset", next_attempt_at=NOW)
    roundup = await _row(db_session, u, kind="weekly_roundup", next_attempt_at=NOW)
    ids = (confirm.id, reset.id, roundup.id)
    sender = FakeSender()

    for i in ids:
        await send_one(db_session, i, sender, NOW)

    assert [c.text for c in sender.calls] == ["Text"] * 3  # sent with the body
    db_session.expire_all()
    confirm_id, reset_id, roundup_id = ids
    for i in (confirm_id, reset_id):
        row = await db_session.get(EmailOutbox, i)
        assert (row.status, row.text_body, row.html_body) == ("sent", None, None)
    kept = await db_session.get(EmailOutbox, roundup_id)
    assert (kept.text_body, kept.html_body) == ("Text", "<p>Html</p>")


async def test_failed_link_email_keeps_body_for_retry(db_session, make_user, monkeypatch):
    _with_resend_key(monkeypatch)
    row = await _row(db_session, await make_user(), kind="password_reset", next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("503:x", retryable=True)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.text_body, row.html_body) == ("pending", "Text", "<p>Html</p>")


async def test_log_sender_keeps_link_email_bodies(db_session, make_user, monkeypatch):
    """Dev, CI and e2e (no key): the dev mailbox reads links from the bodies."""
    from app.core.config import get_settings

    monkeypatch.setenv("RESEND_API_KEY", "")
    get_settings.cache_clear()
    u = await make_user()
    confirm = await _row(db_session, u, kind="confirm_email", next_attempt_at=NOW)
    reset = await _row(db_session, u, kind="password_reset", next_attempt_at=NOW)
    ids = (confirm.id, reset.id)

    for i in ids:
        await send_one(db_session, i, FakeSender(), NOW)

    db_session.expire_all()
    for i in ids:
        row = await db_session.get(EmailOutbox, i)
        assert (row.status, row.text_body, row.html_body) == ("sent", "Text", "<p>Html</p>")


@pytest.mark.parametrize(
    ("attempts", "minutes"), [(1, 1), (2, 5), (3, 30), (4, 120), (5, None), (0, None)]
)
def test_next_delay(attempts, minutes):
    expected = None if minutes is None else timedelta(minutes=minutes)
    assert next_delay(attempts) == expected


@pytest.fixture
def production_without_key(monkeypatch, db_session):
    """The workers' tasks, in production with RESEND_API_KEY empty (ruling R18)."""

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("RESEND_API_KEY", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _reloaded(db, row_id) -> EmailOutbox:
    return await db.scalar(
        select(EmailOutbox)
        .where(EmailOutbox.id == row_id)
        .execution_options(populate_existing=True)
    )


async def test_production_without_key_leaves_mail_pending(
    db_session, make_user, production_without_key
):
    from app.workers.email_tasks import _dispatch_email, _send_email

    u = await make_user()
    # Due by the real clock: the tasks read datetime.now().
    past = datetime.now(UTC) - timedelta(minutes=1)
    row = await _row(db_session, u, kind="password_reset", next_attempt_at=past)
    row_id = row.id

    await _dispatch_email()
    await _send_email(row_id)

    row = await _reloaded(db_session, row_id)
    assert row.status == "pending"
    assert row.attempts == 0
    assert row.provider_id is None
    assert row.sent_at is None
    assert row.last_error is None
    assert row.text_body == "Text"  # kept: it is sent once a key is set


def _capture_log(monkeypatch) -> list[tuple[str, dict]]:
    from app.workers import email_tasks

    events: list[tuple[str, dict]] = []

    class Capture:
        def warning(self, event, **kw):
            events.append((event, kw))

        info = warning

    monkeypatch.setattr(email_tasks, "log", Capture())
    return events


async def test_production_without_key_logs_the_reason_not_the_address(
    db_session, make_user, production_without_key, monkeypatch
):
    from app.workers.email_tasks import _dispatch_email

    events = _capture_log(monkeypatch)
    u = await make_user()
    await _row(db_session, u, next_attempt_at=datetime.now(UTC) - timedelta(minutes=1))

    await _dispatch_email()

    assert events == [("email_not_sent", {"reason": "no_resend_key", "waiting": 1})]
    assert u.email not in repr(events)


async def test_production_without_key_quiet_when_nothing_waits(
    db_session, production_without_key, monkeypatch
):
    from app.workers.email_tasks import _dispatch_email

    await db_session.execute(delete(EmailOutbox))
    await db_session.commit()
    events = _capture_log(monkeypatch)

    await _dispatch_email()

    assert events == []


# Final review, item 9: a link email that failed keeps no link either.


@pytest.mark.parametrize("kind", ["confirm_email", "password_reset", "account_restore"])
async def test_failed_link_email_loses_bodies_with_resend_key(
    db_session, make_user, monkeypatch, kind
):
    _with_resend_key(monkeypatch)
    u = await make_user()
    if kind == "account_restore":  # goes only while the account waits to be deleted
        u.deleted_at, u.hard_delete_after = NOW, NOW + timedelta(days=7)
    row = await _row(db_session, u, kind=kind, next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("422:bad", retryable=False)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.text_body, row.html_body) == ("failed", None, None)


async def test_failed_roundup_keeps_body(db_session, make_user, monkeypatch):
    _with_resend_key(monkeypatch)
    row = await _row(db_session, await make_user(), kind="weekly_roundup", next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("422:bad", retryable=False)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.text_body) == ("failed", "Text")


async def test_log_sender_keeps_failed_link_email_bodies(db_session, make_user, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "")
    get_settings.cache_clear()
    row = await _row(db_session, await make_user(), kind="password_reset", next_attempt_at=NOW)

    await send_one(db_session, row.id, FakeSender(SendError("422:bad", retryable=False)), NOW)

    await db_session.refresh(row)
    assert (row.status, row.text_body) == ("failed", "Text")


async def test_prune_clears_failed_bodies(db_session, make_user):
    """Failed mail loses its bodies after 7 days, as sent mail does; the link kinds
    already lost theirs when they failed, if a Resend key is set."""
    u = await make_user()
    old_link = await _row(db_session, u, status="failed", created_at=NOW - timedelta(days=8))
    new_link = await _row(db_session, u, status="failed", created_at=NOW - timedelta(days=6))
    old_roundup = await _row(
        db_session, u, kind="weekly_roundup", status="failed", created_at=NOW - timedelta(days=8)
    )
    pending = await _row(db_session, u, created_at=NOW - timedelta(days=8))
    ids = (old_link.id, new_link.id, old_roundup.id, pending.id)

    await prune(db_session, NOW)

    db_session.expire_all()
    bodies = [((r := await db_session.get(EmailOutbox, i)).text_body, r.html_body) for i in ids]
    assert bodies == [
        (None, None),
        ("Text", "<p>Html</p>"),
        (None, None),
        ("Text", "<p>Html</p>"),
    ]


# ---------------------------------------------------------------------------
# Addresses that can never receive mail (RFC 2606, RFC 6761): the deploy's smoke test
# signs up smoke+<n>@example.com, and every sign-up now sends a confirm email.
# ---------------------------------------------------------------------------


class DeliveringSender(FakeSender):
    """Stands in for Resend: it really delivers, so it must never get these addresses."""

    delivers = True


@pytest.mark.parametrize(
    "address",
    [
        "smoke+1797873739@example.com",
        "a@EXAMPLE.COM",
        "a@mail.example.com",
        "a@example.net",
        "a@example.org",
        "a@host.test",
        "a@host.invalid",
        "a@localhost",
        "a@host.localhost",
        "a@host.example",
    ],
)
async def test_reserved_test_domains_are_skipped_not_sent(db_session, make_user, address):
    row = await _row(db_session, await make_user(email=address), next_attempt_at=NOW)
    sender = DeliveringSender()

    await send_one(db_session, row.id, sender, NOW)

    await db_session.refresh(row)
    assert sender.calls == []
    assert (row.status, row.last_error, row.text_body, row.html_body) == (
        "skipped",
        "reserved_domain",
        None,
        None,
    )


@pytest.mark.parametrize(
    "address", ["a@gmail.com", "a@myexample.com", "a@example.com.au", "a@testing.org"]
)
async def test_real_domains_still_send(db_session, make_user, address):
    row = await _row(db_session, await make_user(email=address), next_attempt_at=NOW)
    sender = DeliveringSender()

    await send_one(db_session, row.id, sender, NOW)

    await db_session.refresh(row)
    assert row.status == "sent"
    assert [c.to for c in sender.calls] == [address]


async def test_log_sender_keeps_reserved_domains_for_the_dev_mailbox(db_session, make_user):
    """Dev, CI and the browser tests sign up @example.com people and read their links."""
    from app.services.email.sender import LogSender

    assert getattr(LogSender, "delivers", None) is False
    row = await _row(db_session, await make_user(email="e2e@example.com"), next_attempt_at=NOW)

    await send_one(db_session, row.id, LogSender(), NOW)

    await db_session.refresh(row)
    assert (row.status, row.text_body) == ("sent", "Text")


def test_resend_sender_delivers():
    from app.services.email.sender import ResendSender

    assert ResendSender.delivers is True


# ---------------------------------------------------------------------------
# The dispatcher: limits stop the batch, crashes back off
# ---------------------------------------------------------------------------


@pytest.fixture
def worker_with(monkeypatch, db_session):
    """The workers' tasks with a given sender, on the test's session."""

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)

    def use(sender) -> None:
        monkeypatch.setattr("app.services.email.sender.get_sender", lambda: sender)

    return use


async def _due_rows(db, u, n: int) -> list:
    rows = []
    for i in range(n):
        rows.append(
            await _row(db, u, next_attempt_at=datetime.now(UTC) - timedelta(minutes=10 - i))
        )
    return [r.id for r in rows]


def _next_utc_midnight() -> datetime:
    now = datetime.now(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


async def test_dispatch_stops_after_the_per_second_limit(db_session, make_user, worker_with):
    from app.workers.email_tasks import _dispatch_email

    ids = await _due_rows(db_session, await make_user(), 3)
    sender = FakeSender(SendError("429:rate_limit_exceeded", retryable=True, limit="rate"))
    worker_with(sender)

    await _dispatch_email()

    assert len(sender.calls) == 1
    rest = [await _reloaded(db_session, i) for i in ids[1:]]
    assert all(r.status == "pending" and r.attempts == 0 for r in rest)


@pytest.mark.parametrize("limit", ["daily", "monthly"])
async def test_dispatch_holds_everything_after_a_quota(db_session, make_user, worker_with, limit):
    from app.workers.email_tasks import _dispatch_email

    ids = await _due_rows(db_session, await make_user(), 3)
    sender = FakeSender(SendError(f"429:{limit}", retryable=True, limit=limit))
    worker_with(sender)

    await _dispatch_email()

    assert len(sender.calls) == 1
    rows = [await _reloaded(db_session, i) for i in ids]
    assert {r.next_attempt_at for r in rows} == {_next_utc_midnight()}
    assert all(r.attempts == 0 for r in rows)


async def test_dispatch_backs_off_a_mail_that_crashes_outside_the_sender(
    db_session, make_user, worker_with, monkeypatch
):
    from app.services.email import outbox
    from app.workers.email_tasks import _dispatch_email

    u = await make_user()
    crashing = await _row(db_session, u, kind="weekly_roundup", next_attempt_at=datetime.now(UTC))
    crashing_id = crashing.id

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(outbox, "_roundup_still_wanted", boom)
    worker_with(FakeSender())
    before = datetime.now(UTC)

    await _dispatch_email()

    row = await _reloaded(db_session, crashing_id)
    assert (row.status, row.attempts, row.last_error) == ("pending", 1, "error:RuntimeError")
    assert row.next_attempt_at >= before + timedelta(minutes=1)


async def test_send_email_task_backs_off_a_crash_too(
    db_session, make_user, worker_with, monkeypatch
):
    from app.services.email import outbox
    from app.workers.email_tasks import _send_email

    row = await _row(
        db_session, await make_user(), kind="weekly_roundup", next_attempt_at=datetime.now(UTC)
    )
    row_id = row.id

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(outbox, "_roundup_still_wanted", boom)
    worker_with(FakeSender())

    await _send_email(row_id)

    got = await _reloaded(db_session, row_id)
    assert (got.attempts, got.last_error) == (1, "error:RuntimeError")
