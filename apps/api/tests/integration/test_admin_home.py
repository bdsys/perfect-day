"""The admin home page: five cards, the offsite button, the audit list (tracker row 62)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.models import AdminStatus, AuditLog, EmailDailySends, EmailOutbox
from tests.integration.admin_helpers import admin_sign_in, make_admin

CARD_TITLES = [
    "Backups",
    "Storage",
    "Site",
    "Scans and AI",
    "Local AI (gateway)",
    "People",
    "Email",
]


def _status_dir(admin_client):
    return admin_client._transport.app.state.test_status_dir


async def test_home_shows_five_cards_with_missing_status_files(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert r.status_code == 200
    for title in CARD_TITLES:
        assert f">{title}<" in r.text
    assert "read backup-status.json." in r.text  # "Can't read …", escaped by Jinja


async def test_home_reads_backup_status_file(admin_client, sync_engine):
    make_admin(sync_engine)
    now = datetime.now(UTC)
    (_status_dir(admin_client) / "backup-status.json").write_text(
        json.dumps(
            {
                "result": "ok",
                "error": None,
                "last_attempt": (now - timedelta(hours=2)).isoformat(),
                "last_local_success": (now - timedelta(hours=2)).isoformat(),
                "last_nas_success": (now - timedelta(hours=2)).isoformat(),
                "night": now.date().isoformat(),
                "sizes": {"db.sql.gz.age": 2048},
                "nas_nights": 12,
            }
        )
    )
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "backup-status.json" not in r.text
    assert "Nights on the NAS" in r.text
    assert ">12<" in r.text


async def test_home_shows_storage_from_garage(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "Free disk" in r.text


async def test_offsite_button_records_today_and_audits(admin_client, sync_engine):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/offsite", data={"csrf": csrf})
    assert r.status_code == 303
    with Session(sync_engine) as db:
        row = db.get(AdminStatus, "offsite_copy")
        assert row is not None
        assert row.value == {"date": datetime.now(UTC).date().isoformat()}
        assert db.query(AuditLog).filter(AuditLog.action == "admin.offsite.record").count() == 1
    home = await admin_client.get("/")
    assert "admin.offsite.record" in home.text


async def test_offsite_needs_csrf(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.post("/offsite", data={"csrf": "wrong"})
    assert r.status_code == 403
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "offsite_copy") is None


async def test_home_requires_sign_in(admin_client):
    r = await admin_client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


# ---------------------------------------------------------------------------
# Local AI (gateway) switch, row 28
# ---------------------------------------------------------------------------

GATEWAY_KEY = "sk-gateway-secret-key-0123456789"


def _gateway_set_up(monkeypatch, url="http://litellm:4000/v1"):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_gateway_url", url)
    monkeypatch.setattr(get_settings(), "llm_gateway_key", GATEWAY_KEY)


async def test_gateway_switch_flips_and_audits(admin_client, sync_engine, monkeypatch):
    _gateway_set_up(monkeypatch)
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    home = await admin_client.get("/")
    assert ">Local AI (gateway)<" in home.text
    assert "Off: drafts go to Claude" in home.text
    assert GATEWAY_KEY not in home.text

    assert 'name="enabled" value="on"' in home.text

    r = await admin_client.post("/llm-gateway", data={"csrf": csrf, "enabled": "on"})
    assert r.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway").value == {"enabled": True}
    # A double submit sets the same value again; it never flips back (final review M-3).
    await admin_client.post("/llm-gateway", data={"csrf": csrf, "enabled": "on"})
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway").value == {"enabled": True}
    home = await admin_client.get("/")
    assert 'name="enabled" value="off"' in home.text
    r = await admin_client.post("/llm-gateway", data={"csrf": csrf, "enabled": "off"})
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway").value == {"enabled": False}
        actions = [a.action for a in db.query(AuditLog).order_by(AuditLog.created_at)]
    assert actions[-3:] == ["admin.llm_gateway.on", "admin.llm_gateway.on", "admin.llm_gateway.off"]


async def test_gateway_switch_refuses_an_unknown_value(admin_client, sync_engine, monkeypatch):
    _gateway_set_up(monkeypatch)
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/llm-gateway", data={"csrf": csrf, "enabled": "maybe"})
    assert r.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway") is None


async def test_gateway_switch_does_nothing_when_not_set_up(admin_client, sync_engine, monkeypatch):
    _gateway_set_up(monkeypatch, url="")
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    home = await admin_client.get("/")
    assert "Not set up" in home.text
    assert 'action="/llm-gateway"' not in home.text
    r = await admin_client.post("/llm-gateway", data={"csrf": csrf, "enabled": "on"})
    assert r.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway") is None
        assert db.query(AuditLog).filter(AuditLog.action.like("admin.llm_gateway%")).count() == 0


async def test_gateway_switch_needs_csrf(admin_client, sync_engine, monkeypatch):
    _gateway_set_up(monkeypatch)
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.post("/llm-gateway", data={"csrf": "wrong", "enabled": "on"})
    assert r.status_code == 403
    with Session(sync_engine) as db:
        assert db.get(AdminStatus, "llm_gateway") is None


async def test_home_email_card_shows_a_failure_without_subject_or_address(
    admin_client, sync_engine
):
    uid = make_admin(sync_engine)
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        db.add_all(
            [
                EmailOutbox(
                    id=uuid.uuid4(), user_id=uid, to_address="mom@example.com",
                    kind="weekly_roundup", subject="SECRET-SUBJECT", text_body="SECRET-BODY",
                    status="failed", attempts=5, last_error="503:internal_server_error",
                    created_at=now - timedelta(minutes=30),
                ),
                EmailOutbox(
                    id=uuid.uuid4(), user_id=uid, to_address="dad@example.com",
                    kind="confirm_email", subject="SECRET-SUBJECT", text_body="SECRET-BODY",
                    status="sent", attempts=1, sent_at=now, created_at=now,
                ),
                EmailDailySends(day=now.date(), sent=1),
            ]
        )
        db.commit()
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert r.status_code == 200
    assert "Sent today: 1 of 100" in r.text
    assert "1 email failed in the last 24 hours; the latest, at " in r.text
    assert "m•••@example.com" in r.text
    for secret in ("SECRET-SUBJECT", "SECRET-BODY", "mom@example.com"):
        assert secret not in r.text
    # Why it failed, in plain words with its code, and where to look next.
    assert (
        "failed, 30 min ago, after 5 tries: Resend had a problem on its side"
        " (503:internal_server_error)" in r.text
    )
    assert 'href="/logs?service=worker&amp;severity=critical' in r.text


async def test_home_email_card_counts_waiting_mail(admin_client, sync_engine):
    from app.admin.sources import email_stats

    uid = make_admin(sync_engine)
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        db.add_all(
            [
                EmailOutbox(
                    id=uuid.uuid4(), user_id=uid, to_address="a@example.com",
                    kind="confirm_email", subject="s", status="pending",
                    created_at=now - timedelta(minutes=age),
                    next_attempt_at=now - timedelta(minutes=age),
                )
                for age in (25, 2)
            ]
            + [
                EmailOutbox(
                    id=uuid.uuid4(), user_id=uid, to_address="b@example.com",
                    kind=kind, subject="s", status=status, created_at=now - timedelta(hours=2),
                )
                for kind, status in (("weekly_roundup", "skipped"), ("password_reset", "sent"))
            ]
        )
        db.commit()
        stats = email_stats(db, now)
    assert stats.waiting == 2
    assert stats.oldest_waiting == now - timedelta(minutes=25)
    assert stats.sent_today == 0  # the day's count, not the rows: nothing was counted

    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "2, oldest queued 25 min ago" in r.text
    assert "2 emails due and not sent, the oldest for 25 min" in r.text


async def test_home_email_card_tells_due_mail_from_mail_waiting_its_turn(
    admin_client, sync_engine
):
    from app.admin.sources import email_stats

    uid = make_admin(sync_engine)
    now = datetime.now(UTC)

    def row(kind: str, queued: int, due: int) -> EmailOutbox:
        # queued and due: minutes ago; a negative due is a next try still to come.
        return EmailOutbox(
            id=uuid.uuid4(), user_id=uid, to_address="a@example.com", kind=kind,
            subject="s", status="pending", created_at=now - timedelta(minutes=queued),
            next_attempt_at=now - timedelta(minutes=due),
        )

    with Session(sync_engine) as db:
        db.add_all(
            [
                row("password_reset", 180, -30),  # in a retry's backoff
                row("confirm_email", 25, 20),  # due 20 min and not sent: stuck
                row("weekly_roundup", 60, 45),  # due, but round-ups wait at the cap
            ]
        )
        db.add(EmailDailySends(day=now.date(), sent=90))
        db.commit()
        stats = email_stats(db, now)
        assert stats.waiting == 3
        assert stats.oldest_waiting == now - timedelta(minutes=180)
        assert stats.due == 1
        assert stats.oldest_due == now - timedelta(minutes=20)
        assert stats.next_try == now + timedelta(minutes=30)

        # Under the cap the round-up is due like the rest.
        db.get(EmailDailySends, now.date()).sent = 89
        db.commit()
        stats = email_stats(db, now)
        assert stats.due == 2
        assert stats.oldest_due == now - timedelta(minutes=45)

    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "2 emails due and not sent, the oldest for 45 min" in r.text


async def test_home_email_card_is_quiet_while_mail_waits_for_its_next_try(
    admin_client, sync_engine
):
    uid = make_admin(sync_engine)
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        db.add(
            EmailOutbox(
                id=uuid.uuid4(), user_id=uid, to_address="a@example.com",
                kind="weekly_roundup", subject="s", status="pending",
                created_at=now - timedelta(hours=5), next_attempt_at=now + timedelta(hours=1),
            )
        )
        db.commit()

    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "1, oldest queued 5 h ago, next try" in r.text
    assert "due and not sent" not in r.text


async def test_home_email_card_counts_mail_to_accounts_deleted_since(admin_client, sync_engine):
    """The day's count outlives the outbox rows, which go with their account."""
    make_admin(sync_engine)
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        db.add_all(
            [
                EmailDailySends(day=now.date(), sent=3),
                EmailDailySends(day=now.date() - timedelta(days=1), sent=40),
            ]
        )
        db.commit()
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert "Sent today: 3 of 100" in r.text
