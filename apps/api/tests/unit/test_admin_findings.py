"""Needs attention says what to look at (tracker row 117): every reason a card is amber
or red is a finding with what is wrong and what to do."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.admin import cards
from app.admin.cards import GarageInfo, OverdueRow, PeopleStats, ScanAiStats
from tests.unit.test_admin_cards import (
    CERT_OK,
    DELETIONS,
    DEPLOY,
    GOOD_DRILL,
    GOOD_OFFSITE,
    NOW,
    UP,
    _places,
    _telemetry,
    good_status,
    iso,
)


def texts(card) -> list[str]:
    return [f.text for f in card.findings]


def test_all_ok_has_no_findings():
    backups = cards.backups_card(good_status(), GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert backups.findings == []
    assert cards.site_card(DEPLOY, UP, CERT_OK, NOW).findings == []


def test_no_drill_says_run_one():
    card = cards.backups_card(good_status(), None, GOOD_OFFSITE, NOW, DELETIONS)
    assert texts(card) == ["No restore drill has ever been run. Run one: deploy/nuc-ops.md § B7."]
    assert card.findings[0].state == "warning" and card.findings[0].code == "drill-never"


def _with_deletions(deletions, held=0):
    return cards.backups_card(good_status(), GOOD_DRILL, GOOD_OFFSITE, NOW, deletions, held)


def test_the_list_of_deletions():
    """Row 67: without a fresh copy of it, a restore brings deleted accounts back."""
    good = _with_deletions(DELETIONS)
    assert dict(good.lines)["Deletion list"] == "40 records, copied 8 h ago"
    assert good.state == "ok"

    for missing in (None, {}, {"result": "ok", "last_copy": "yesterday"}):
        card = _with_deletions(missing)
        if missing == {}:
            assert [f.code for f in card.findings] == ["deletions-stale"]
        else:
            assert [f.code for f in card.findings] == ["deletions-never"]
            assert "30-backup.sh" in texts(card)[0]

    failed = {**DELETIONS, "result": "nas_failed", "error": "rsync exit 10"}
    card = _with_deletions(failed)
    assert [(f.code, f.state) for f in card.findings] == [("deletions-failed", "warning")]
    assert "rsync exit 10" in texts(card)[0]

    card = _with_deletions({**failed, "last_copy": iso(timedelta(hours=27))})
    assert [(f.code, f.state) for f in card.findings] == [("deletions-stale", "problem")]
    assert "27 h ago" in texts(card)[0] and "rsync exit 10" in texts(card)[0]


def test_a_diary_waiting_for_its_new_owner_after_a_restore():
    card = _with_deletions(DELETIONS, held=1)
    assert [f.code for f in card.findings] == ["deletions-held"]
    assert texts(card)[0].startswith("1 diary is hidden since the last restore")


def test_old_drill():
    drill = {**GOOD_DRILL, "finished_at": iso(timedelta(days=120))}
    assert texts(cards.backups_card(good_status(), drill, GOOD_OFFSITE, NOW, DELETIONS)) == [
        "The last restore drill is 120 days old (over 90). Run one: deploy/nuc-ops.md § B7."
    ]


def test_failed_drill():
    drill = {**GOOD_DRILL, "result": "failed"}
    assert texts(cards.backups_card(good_status(), drill, GOOD_OFFSITE, NOW, DELETIONS)) == [
        "The last restore drill failed. See deploy/nuc-ops.md § B7."
    ]


@pytest.mark.parametrize("result", ["failed", "nas_failed"])
def test_failed_backup_names_the_error(result):
    status = good_status(result=result, error="NAS did not answer")
    assert texts(cards.backups_card(status, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)) == [
        "Last night's backup failed: NAS did not answer. See deploy/nuc-ops.md § B7."
    ]


def test_backup_warning_result():
    status = good_status(result="warning", error="slow NAS")
    assert texts(cards.backups_card(status, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)) == [
        "Last night's backup finished with a warning: slow NAS. See deploy/nuc-ops.md § B7."
    ]


def test_stale_nas_copy():
    status = good_status(last_nas_success=iso(timedelta(hours=50)))
    assert texts(cards.backups_card(status, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)) == [
        "No NAS copy for 50 h (over 36). Check last night's backup: deploy/nuc-ops.md § B7."
    ]


def test_offsite_never_and_old():
    assert texts(cards.backups_card(good_status(), GOOD_DRILL, None, NOW, DELETIONS)) == [
        "No offsite copy recorded. Take one, then press Offsite copy taken."
    ]
    old = {"date": (NOW - timedelta(days=100)).date().isoformat()}
    assert texts(cards.backups_card(good_status(), GOOD_DRILL, old, NOW, DELETIONS)) == [
        "The offsite copy is 100 days old (over 90). Take a new one, then press Offsite copy taken."
    ]


def test_storage_findings():
    sick = GarageInfo(healthy=False, objects=1, bytes=1, disk_free=50, disk_total=100)
    assert texts(cards.storage_card(sick, NOW)) == [
        "Garage, the photo store, reports it isn't healthy. See deploy/nuc-ops.md § B-Storage."
    ]
    full = GarageInfo(healthy=True, objects=1, bytes=1, disk_free=5, disk_total=100)
    assert texts(cards.storage_card(full, NOW)) == [
        "Free disk is 5% (under 10%). Free space on the NUC."
    ]
    low = GarageInfo(healthy=True, objects=1, bytes=1, disk_free=15, disk_total=100)
    assert texts(cards.storage_card(low, NOW)) == [
        "Free disk is 15% (under 20%). Free space on the NUC soon."
    ]


def test_site_service_down():
    card = cards.site_card(DEPLOY, {**UP, "worker": False}, CERT_OK, NOW)
    assert texts(card) == ["Worker is down. Check: docker compose --profile nuc ps worker."]
    assert card.findings[0].code == "worker"


def test_site_failed_deploy_and_cert():
    card = cards.site_card({**DEPLOY, "result": "failed"}, UP, CERT_OK, NOW)
    assert texts(card) == [
        "The last deploy (abc1234) failed. See deploy/nuc-ops.md § B-Update and § B-Rollback."
    ]
    soon = NOW.date() + timedelta(days=30)
    assert texts(cards.site_card(DEPLOY, UP, soon, NOW)) == [
        "The origin certificate expires in 30 days. Renew it: deploy/cloudflare.md § Section 4."
    ]


def test_site_town_list_note_becomes_a_finding():
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(65, error="HTTP 503"))
    assert len(card.findings) == 1 and card.findings[0].code == "town-list"
    assert "HTTP 503" in card.findings[0].text


def test_scans_and_ai_findings():
    stats = ScanAiStats(
        failed_scans_24h=2, partial_scans_24h=1, dropped_google_7d=1,
        ai_drafts_month=9, ai_failed_month=3, ai_cost_month=Decimal("1"), ai_unpriced_month=4,
    )  # fmt: skip
    check = {"checked_at": iso(timedelta(days=1)), "warnings": []}
    assert texts(cards.scans_ai_card(stats, check, NOW)) == [
        "4 AI calls this month have no known price: add the model to app/services/ai_costs.py.",
        "2 scans failed and 1 was partial in the last 24 h. See the Logs page (worker).",
        "1 Google connection dropped in the last 7 days. The family reconnects in Settings.",
        "3 AI drafts failed this month. See the Logs page (worker).",
    ]


def test_model_check_findings():
    stats = ScanAiStats(0, 0, 0, 1, 0)
    assert texts(cards.scans_ai_card(stats, None, NOW)) == [
        "The weekly model check hasn't run yet. It runs Mondays at 06:00 UTC."
    ]
    old = {"checked_at": iso(timedelta(days=10)), "warnings": []}
    assert texts(cards.scans_ai_card(stats, old, NOW)) == [
        "The weekly model check is 10 days old. Check that beat is running."
    ]
    warn = {"checked_at": iso(timedelta(days=1)),
            "warnings": [{"code": "retiring", "model": "claude-x"}]}  # fmt: skip
    assert texts(cards.scans_ai_card(stats, warn, NOW)) == [
        "The model check warns: retiring: claude-x. See design/04-llm-integration.md."
    ]


def test_people_overdue():
    row = OverdueRow("user", __import__("uuid").uuid4(), "a@example.com", NOW - timedelta(days=1))
    card = cards.people_card(PeopleStats({}, 0, 0, 0), [row], NOW)
    assert texts(card) == [
        "1 delete is over 2 h overdue: the hourly delete job isn't keeping up."
        " Check worker and beat on the Logs page."
    ]


def test_gateway_finding_is_its_status():
    card = cards.llm_gateway_card(True, {"enabled": True}, None, None, NOW)
    assert texts(card) == [
        "Local AI is on but not in use (last check: none yet); drafts go to Claude."
    ]


def test_unreadable_card_finding():
    card = cards.backups_card(None, None, None, NOW, DELETIONS)
    assert texts(card) == ["Can't read backup-status.json."]


def test_telemetry_findings_are_exact():
    assert texts(cards.telemetry_card(_telemetry(ready=False), NOW)) == [
        "The telemetry container isn't answering. Check it: deploy/nuc-ops.md § B-Telemetry."
    ]
    stale = cards.telemetry_card(_telemetry(changed_minutes_ago=20), NOW)
    assert texts(stale) == [
        "Not reaching Grafana since 11:40 UTC (20 min). Check the key and the container:"
        " deploy/nuc-ops.md § B-Telemetry."
    ]
    assert [f.state for f in stale.findings] == ["problem"]


def test_every_non_ok_card_has_a_finding():
    """No card may be amber or red without saying why."""
    samples = [
        cards.backups_card(good_status(), None, None, NOW, DELETIONS),
        cards.storage_card(GarageInfo(True, 1, 1, 15, 100), NOW),
        cards.site_card(None, None, None, NOW),
        cards.scans_ai_card(None, None, NOW),
        cards.people_card(None, None, NOW),
        cards.telemetry_card(None, NOW),
        cards.telemetry_card(_telemetry(changed_minutes_ago=30), NOW),
    ]
    for card in samples:
        assert card.state != "ok" and card.findings, card.title
