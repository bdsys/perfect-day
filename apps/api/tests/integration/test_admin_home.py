"""The admin home page: five cards, the offsite button, the audit list (tracker row 62)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.models import AdminStatus, AuditLog
from tests.integration.admin_helpers import admin_sign_in, make_admin

CARD_TITLES = ["Backups", "Storage", "Site", "Scans and AI", "People"]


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
