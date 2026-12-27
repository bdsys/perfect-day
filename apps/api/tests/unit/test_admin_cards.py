"""The admin home page's health cards: thresholds and unreadable sources (tracker row 62)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.admin import cards
from app.admin.cards import (
    EmailRow,
    EmailStats,
    GarageInfo,
    OverdueRow,
    PeopleStats,
    ScanAiStats,
    TelemetryInfo,
)

NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)


def iso(delta: timedelta) -> str:
    return (NOW - delta).isoformat()


def good_status(**over) -> dict:
    s = {
        "result": "ok",
        "error": None,
        "last_attempt": iso(timedelta(hours=10)),
        "last_local_success": iso(timedelta(hours=10)),
        "last_nas_success": iso(timedelta(hours=10)),
        "night": "2026-12-05",
        "sizes": {"db.sql.gz.age": 1000},
        "nas_nights": 33,
    }
    s.update(over)
    return s


GOOD_DRILL = {"finished_at": iso(timedelta(days=30)), "night": "2026-11-05", "result": "passed"}
GOOD_OFFSITE = {"date": (NOW - timedelta(days=30)).date().isoformat()}
DELETIONS = {"result": "ok", "error": None, "records": 40, "last_copy": iso(timedelta(hours=8))}


# Backups -------------------------------------------------------------------


def test_backups_ok() -> None:
    assert cards.backups_card(good_status(), GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS).state == "ok"


def test_backups_problem_no_nas_success_36h() -> None:
    s = good_status(last_nas_success=iso(timedelta(hours=36, minutes=1)))
    assert cards.backups_card(s, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS).state == "problem"


def test_backups_ok_at_35_hours() -> None:
    s = good_status(last_nas_success=iso(timedelta(hours=35)))
    assert cards.backups_card(s, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS).state == "ok"


@pytest.mark.parametrize("result", ["failed", "nas_failed"])
def test_backups_problem_failed(result: str) -> None:
    s = good_status(result=result, error="boom")
    card = cards.backups_card(s, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert card.state == "problem"
    assert any("boom" in v for _, v in card.lines)


def test_backups_warning_result_warning() -> None:
    s = good_status(result="warning")
    assert cards.backups_card(s, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS).state == "warning"


def test_backups_warning_when_an_old_dump_could_not_be_deleted() -> None:
    dumps = {"checked_at": iso(timedelta(hours=10)), "deleted": 1, "error": "could not delete x"}
    card = cards.backups_card(good_status(dumps=dumps), GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert ("Last night", "ok") in card.lines
    assert [(f.code, f.state, f.text) for f in card.findings] == [
        (
            "old-dumps",
            "warning",
            "Clearing old database dumps failed: could not delete x. "
            "The backups themselves aren't affected. See deploy/nuc-ops.md § B7.",
        )
    ]


@pytest.mark.parametrize("dumps", [None, {"deleted": 2, "error": None}, "odd"])
def test_backups_ok_whatever_else_dumps_says(dumps) -> None:
    card = cards.backups_card(good_status(dumps=dumps), GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert card.state == "ok"


@pytest.mark.parametrize("drill", [None, {**GOOD_DRILL, "finished_at": iso(timedelta(days=91))}])
def test_backups_warning_no_drill_90_days(drill) -> None:
    assert cards.backups_card(good_status(), drill, GOOD_OFFSITE, NOW, DELETIONS).state == "warning"


def test_backups_problem_failed_drill() -> None:
    drill = {**GOOD_DRILL, "result": "failed"}
    assert cards.backups_card(good_status(), drill, GOOD_OFFSITE, NOW, DELETIONS).state == "problem"


@pytest.mark.parametrize("offsite", [None, {"date": (NOW - timedelta(days=91)).date().isoformat()}])
def test_backups_warning_no_offsite_90_days(offsite) -> None:
    assert cards.backups_card(good_status(), GOOD_DRILL, offsite, NOW, DELETIONS).state == "warning"


def test_backups_problem_when_status_missing() -> None:
    card = cards.backups_card(None, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert card.state == "problem"
    assert "backup-status.json" in (card.note or "")


@pytest.mark.parametrize("bad", ["yesterday", None, 5])
def test_backups_problem_on_bad_timestamp(bad) -> None:
    status = good_status(last_nas_success=bad)
    card = cards.backups_card(status, GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS)
    assert card.state == "problem"


def test_backups_bad_drill_file_is_problem() -> None:
    drill = {"finished_at": "soon", "result": "passed"}
    assert cards.backups_card(good_status(), drill, GOOD_OFFSITE, NOW, DELETIONS).state == "problem"


def test_read_status_file_half_written(tmp_path) -> None:
    (tmp_path / "a.json").write_text('{"result": "ok"')
    (tmp_path / "b.json").write_text("[1, 2]")
    (tmp_path / "c.json").write_text('{"result": "ok"}')
    assert cards.read_status_file(tmp_path, "a.json") is None
    assert cards.read_status_file(tmp_path, "b.json") is None
    assert cards.read_status_file(tmp_path, "missing.json") is None
    assert cards.read_status_file(tmp_path, "c.json") == {"result": "ok"}


def test_read_status_file_unreadable_dir(tmp_path) -> None:
    assert cards.read_status_file(tmp_path / "nope", "a.json") is None


# Site ----------------------------------------------------------------------

UP = {"api": True, "web": True, "worker": True, "beat": True}
DEPLOY = {"commit": "abc1234def", "finished_at": iso(timedelta(days=1)), "result": "ok"}
CERT_OK = date(2027, 11, 16)


def test_site_ok() -> None:
    assert cards.site_card(DEPLOY, UP, CERT_OK, NOW).state == "ok"


# Site: the offline town list (row 89) -------------------------------------


def _places(days: int | None, *, rows: int | None = 130_412, error: str | None = None, max_age=30):
    from app.admin.cards import PlaceListInfo

    return PlaceListInfo(
        row_count=rows if days is not None else None,
        loaded_at=NOW - timedelta(days=days) if days is not None else None,
        last_error=error,
        last_error_at=NOW - timedelta(hours=3) if error else None,
        max_age_days=max_age,
    )


def _town_line(card) -> str:
    return dict(card.lines)["Town list"]


def test_site_town_list_loaded_recently() -> None:
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(3))
    assert card.state == "ok"
    assert _town_line(card) == "130,412 towns, loaded 3 days ago"


def test_site_town_list_within_twice_its_age_is_still_ok() -> None:
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(45, error="HTTP 503"))
    assert card.state == "ok"


def test_site_town_list_past_twice_its_age_warns_with_the_reason() -> None:
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(65, error="HTTP 503"))
    assert card.state == "warning"
    assert "HTTP 503" in (card.note or "")


def test_site_town_list_never_loaded_warns() -> None:
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(None))
    assert card.state == "warning"
    assert _town_line(card) == "not loaded yet"


def test_site_town_list_never_warns_for_age_when_refreshing_is_off() -> None:
    card = cards.site_card(DEPLOY, UP, CERT_OK, NOW, places=_places(400, max_age=0))
    assert card.state == "ok"
    assert _town_line(card) == "130,412 towns, loaded 400 days ago (refreshing off)"


def test_cert_warning_under_60_days() -> None:
    cert = (NOW + timedelta(days=59)).date()
    assert cards.site_card(DEPLOY, UP, cert, NOW).state == "warning"


def test_cert_problem_under_14_days() -> None:
    cert = (NOW + timedelta(days=13)).date()
    assert cards.site_card(DEPLOY, UP, cert, NOW).state == "problem"


def test_cert_problem_when_unset() -> None:
    assert cards.site_card(DEPLOY, UP, None, NOW).state == "problem"


@pytest.mark.parametrize("down", ["api", "web", "worker", "beat"])
def test_site_problem_when_any_probe_down(down: str) -> None:
    assert cards.site_card(DEPLOY, {**UP, down: False}, CERT_OK, NOW).state == "problem"


def test_site_problem_when_deploy_failed() -> None:
    assert cards.site_card({**DEPLOY, "result": "failed"}, UP, CERT_OK, NOW).state == "problem"


def test_site_problem_when_deploy_file_missing_or_probes_missing() -> None:
    assert cards.site_card(None, UP, CERT_OK, NOW).state == "problem"
    assert cards.site_card(DEPLOY, None, CERT_OK, NOW).state == "problem"


# Storage -------------------------------------------------------------------


def garage(free_pct: float, healthy: bool = True) -> GarageInfo:
    total = 1_000_000
    return GarageInfo(healthy, 10, 5000, int(total * free_pct / 100), total)


def test_storage_problem_unhealthy() -> None:
    assert cards.storage_card(garage(50, healthy=False), NOW).state == "problem"


def test_storage_problem_under_10_percent() -> None:
    assert cards.storage_card(garage(9.9), NOW).state == "problem"


def test_storage_warning_under_20_percent() -> None:
    assert cards.storage_card(garage(19.9), NOW).state == "warning"


def test_storage_ok_at_25_percent() -> None:
    assert cards.storage_card(garage(25), NOW).state == "ok"


def test_storage_problem_when_none() -> None:
    assert cards.storage_card(None, NOW).state == "problem"


def test_storage_problem_when_total_zero() -> None:
    assert cards.storage_card(GarageInfo(True, 0, 0, 0, 0), NOW).state == "problem"


# People --------------------------------------------------------------------

PEOPLE = PeopleStats({"free": 3}, 1, 2, 0)


def test_people_ok_with_no_overdue() -> None:
    assert cards.people_card(PEOPLE, [], NOW).state == "ok"


def test_people_problem_when_any_overdue() -> None:
    row = OverdueRow("user", uuid.uuid4(), "gone@example.com", NOW - timedelta(hours=3))
    card = cards.people_card(PEOPLE, [row], NOW)
    assert card.state == "problem"


def test_people_problem_when_unreadable() -> None:
    assert cards.people_card(None, [], NOW).state == "problem"
    assert cards.people_card(PEOPLE, None, NOW).state == "problem"


# Scans and AI --------------------------------------------------------------

ZERO = ScanAiStats(0, 0, 0, 4, 0)
MODEL_OK = {"checked_at": iso(timedelta(days=2)), "warnings": [], "skipped": False}


def test_scans_ai_ok() -> None:
    assert cards.scans_ai_card(ZERO, MODEL_OK, NOW).state == "ok"


@pytest.mark.parametrize(
    "stats,model",
    [
        (ScanAiStats(1, 0, 0, 4, 0), MODEL_OK),
        (ScanAiStats(0, 1, 0, 4, 0), MODEL_OK),
        (ScanAiStats(0, 0, 1, 4, 0), MODEL_OK),
        (ScanAiStats(0, 0, 0, 4, 1), MODEL_OK),
        (ZERO, {**MODEL_OK, "warnings": [{"code": "anthropic_model_missing", "model": "x"}]}),
        (ZERO, {**MODEL_OK, "checked_at": iso(timedelta(days=9))}),
        (ZERO, None),
    ],
)
def test_scans_ai_warning_cases(stats, model) -> None:
    assert cards.scans_ai_card(stats, model, NOW).state == "warning"


def test_scans_ai_problem_when_database_unreadable() -> None:
    assert cards.scans_ai_card(None, MODEL_OK, NOW).state == "problem"


def test_every_card_has_title_and_time() -> None:
    for card in [
        cards.backups_card(good_status(), GOOD_DRILL, GOOD_OFFSITE, NOW, DELETIONS),
        cards.site_card(DEPLOY, UP, CERT_OK, NOW),
        cards.storage_card(garage(50), NOW),
        cards.people_card(PEOPLE, [], NOW),
        cards.scans_ai_card(ZERO, MODEL_OK, NOW),
    ]:
        assert card.title
        assert card.as_of is not None
        assert card.lines


# ---------------------------------------------------------------------------
# Local AI (gateway), row 28
# ---------------------------------------------------------------------------


def _check(minutes_ago: int = 5, ok: bool = True, reason: str | None = None) -> dict:
    return {"checked_at": iso(timedelta(minutes=minutes_ago)), "ok": ok, "reason": reason}


def test_gateway_card_not_set_up() -> None:
    card = cards.llm_gateway_card(False, {"enabled": True}, _check(), 3, NOW)
    assert card.title == "Local AI (gateway)"
    assert card.state == "ok"
    assert card.lines == [("Status", "Not set up")]


@pytest.mark.parametrize("switch", [None, {"enabled": False}, {"enabled": "yes"}])
def test_gateway_card_off(switch) -> None:
    card = cards.llm_gateway_card(True, switch, _check(), 0, NOW)
    assert card.state == "ok"
    assert ("Status", "Off: drafts go to Claude") in card.lines


def test_gateway_card_on_and_in_use() -> None:
    card = cards.llm_gateway_card(True, {"enabled": True}, _check(minutes_ago=4), 7, NOW)
    assert card.state == "ok"
    assert ("Status", "On") in card.lines
    assert ("Last check", "4 min ago, laptop only") in card.lines
    assert ("Drafts by the laptop, last 24 h", "7") in card.lines


@pytest.mark.parametrize(
    "check,shown",
    [
        (None, "none yet"),
        (_check(minutes_ago=31), "31 min ago, too old"),
        (_check(ok=False, reason="unreachable"), "unreachable"),
        (_check(ok=False, reason="not_laptop_only"), "not_laptop_only"),
        ({"checked_at": "garbage", "ok": True}, "none yet"),
    ],
)
def test_gateway_card_on_but_not_in_use(check, shown) -> None:
    card = cards.llm_gateway_card(True, {"enabled": True}, check, 0, NOW)
    assert card.state == "warning"
    assert ("Status", "On, but not in use: drafts go to Claude") in card.lines
    assert ("Last check", shown) in card.lines


def test_gateway_card_turned_off_by_a_cloud_reply() -> None:
    switch = {"enabled": False, "auto_off": "not_laptop", "at": iso(timedelta(hours=3))}
    card = cards.llm_gateway_card(True, switch, _check(ok=False, reason="not_laptop"), 0, NOW)
    assert card.state == "warning"
    assert ("Status", "Off: drafts go to Claude") in card.lines
    assert (
        "Turned off by itself",
        "3 h ago: a reply came from a model that is not on the laptop",
    ) in card.lines


# --- AI cost on the home card (row 109) --------------------------------------


def test_scans_ai_card_shows_the_months_ai_cost():
    stats = ScanAiStats(0, 0, 0, 4, 0, ai_cost_month=Decimal("1.234"), ai_unpriced_month=0)
    card = cards.scans_ai_card(stats, MODEL_OK, NOW)
    assert ("AI cost this month", "$1.23") in card.lines
    assert card.state == "ok"


def test_scans_ai_card_warns_of_calls_with_no_known_price():
    stats = ScanAiStats(0, 0, 0, 4, 0, ai_cost_month=Decimal("0.5"), ai_unpriced_month=3)
    card = cards.scans_ai_card(stats, MODEL_OK, NOW)
    assert ("AI cost this month", "$0.50, plus 3 calls with no known price") in card.lines
    assert card.state == "warning"


# ---------------------------------------------------------------------------
# Email, row 127
# ---------------------------------------------------------------------------

RECENT = [EmailRow("confirm_email", "m•••@example.com", "sent", NOW - timedelta(minutes=5))]


def test_email_card_shows_sent_today_of_100() -> None:
    card = cards.email_card(EmailStats(7, 0, RECENT), NOW)
    assert card.state == "ok"
    assert ("Sent today", "Sent today: 7 of 100") in card.lines
    assert any("m•••@example.com" in label for label, _ in card.lines)


def test_email_failure_makes_the_card_amber_with_a_finding() -> None:
    card = cards.email_card(EmailStats(7, 2, RECENT), NOW)
    assert card.state == "warning"
    assert [f.code for f in card.findings] == ["email-failed"]
    assert card.findings[0].text == "2 emails failed in the last 24 hours; see the Email card"


def test_email_cap_warns_at_90() -> None:
    assert cards.email_card(EmailStats(89, 0, []), NOW).state == "ok"
    card = cards.email_card(EmailStats(90, 0, []), NOW)
    assert card.state == "warning"
    assert card.findings[0].code == "email-cap"
    assert card.findings[0].text == "Round-ups are waiting until tomorrow"


def test_email_card_waiting_line() -> None:
    card = cards.email_card(EmailStats(7, 0, RECENT), NOW)
    assert ("Waiting", "None") in card.lines
    card = cards.email_card(EmailStats(7, 0, RECENT, 2, NOW - timedelta(minutes=3)), NOW)
    assert ("Waiting", "2, oldest queued 3 min ago") in card.lines
    assert card.state == "ok"


def test_email_due_over_10_minutes_is_a_finding() -> None:
    queued = NOW - timedelta(hours=3)
    ten = cards.email_card(
        EmailStats(7, 0, [], 1, queued, due=1, oldest_due=NOW - timedelta(minutes=10)), NOW
    )
    assert ten.findings == []
    card = cards.email_card(
        EmailStats(7, 0, [], 3, queued, due=2, oldest_due=NOW - timedelta(minutes=11)), NOW
    )
    assert card.state == "warning"
    assert [f.code for f in card.findings] == ["email-waiting"]
    assert card.findings[0].text == (
        "2 emails due and not sent, the oldest for 11 min: check worker and beat on the"
        " Logs page, and that RESEND_API_KEY is set"
    )


def test_mail_waiting_for_its_next_try_is_not_a_finding() -> None:
    # A retry's backoff (up to 2 h, a round-up every 2 h for a day) or a Resend quota
    # held until midnight UTC: queued long ago, but not due, so nothing is stuck.
    card = cards.email_card(
        EmailStats(7, 0, [], 1, NOW - timedelta(hours=3), next_try=NOW + timedelta(minutes=40)),
        NOW,
    )
    assert card.findings == []
    assert card.state == "ok"
    assert ("Waiting", "1, oldest queued 3 h ago, next try 12:40 UTC") in card.lines


def test_waiting_line_leaves_out_the_next_try_while_mail_is_due() -> None:
    card = cards.email_card(
        EmailStats(
            7, 0, [], 2, NOW - timedelta(minutes=3), due=1, oldest_due=NOW - timedelta(minutes=3),
            next_try=NOW + timedelta(minutes=40),
        ),
        NOW,
    )
    assert ("Waiting", "2, oldest queued 3 min ago") in card.lines


KEY = (
    "Resend refused the key or the sender: check RESEND_API_KEY, and that the domain is"
    " still verified at Resend"
)


@pytest.mark.parametrize(
    "code, says",
    [
        ("401:missing_api_key", KEY),
        ("403:validation_error", KEY),
        (
            "422:validation_error",
            "Resend refused this email (an address or a field it won't take); another try"
            " won't help",
        ),
        ("400:invalid_idempotency_key", "Resend refused this email (an address or a field"
         " it won't take); another try won't help"),
        ("503:internal_server_error", "Resend had a problem on its side"),
        ("500:unknown", "Resend had a problem on its side"),
        ("429:rate_limit_exceeded", "Resend's limit, and it ran out of tries"),
        ("network", "Resend couldn't be reached (network or DNS)"),
        ("200:no_id", "Resend answered without an id, so it may have gone: check Resend's"
         " email log"),
        ("error:KeyError", "an error in the app (KeyError): see the worker's log at that time"),
        ("reserved_domain", "a test address, never sent"),
        ("418:teapot", "Resend said 418:teapot"),
        ("odd", "Resend said odd"),
    ],
)
def test_email_reason_in_plain_words(code: str, says: str) -> None:
    assert cards.email_reason(code) == says


def test_failed_email_line_says_why_and_after_how_many_tries() -> None:
    rows = [
        EmailRow("weekly_roundup", "m•••@example.com", "failed", NOW - timedelta(hours=3),
                 "401:missing_api_key", 5),
        EmailRow("password_reset", "d•••@example.com", "failed", NOW - timedelta(hours=1),
                 "422:validation_error", 1),
    ]
    card = cards.email_card(EmailStats(7, 2, rows), NOW)
    assert (
        "weekly_roundup to m•••@example.com",
        f"failed, 3 h ago, after 5 tries: {KEY} (401:missing_api_key)",
    ) in card.lines
    assert (
        "password_reset to d•••@example.com",
        "failed, 1 h ago, after 1 try: Resend refused this email (an address or a field it"
        " won't take); another try won't help (422:validation_error)",
    ) in card.lines


def test_skipped_test_address_says_so_and_other_rows_stay_short() -> None:
    rows = [
        EmailRow("confirm_email", "s•••@example.com", "skipped", NOW - timedelta(minutes=2),
                 "reserved_domain"),
        EmailRow("weekly_roundup", "t•••@example.com", "skipped", NOW - timedelta(minutes=4)),
        EmailRow("confirm_email", "u•••@example.com", "sent", NOW - timedelta(minutes=6)),
    ]
    lines = dict(cards.email_card(EmailStats(7, 0, rows), NOW).lines)
    assert lines["confirm_email to s•••@example.com"] == (
        "skipped, 2 min ago: a test address, never sent"
    )
    assert lines["weekly_roundup to t•••@example.com"] == "skipped, 4 min ago"
    assert lines["confirm_email to u•••@example.com"] == "sent, 6 min ago"


def test_failure_finding_names_the_latest_reason_and_links_to_its_log() -> None:
    stats = EmailStats(
        7, 2, RECENT, last_failure=("503:internal_server_error", NOW - timedelta(minutes=30))
    )
    found = cards.email_card(stats, NOW).findings
    assert [f.code for f in found] == ["email-failed"]
    assert found[0].text == (
        "2 emails failed in the last 24 hours; the latest, at 11:30 UTC: Resend had a"
        " problem on its side"
    )
    # The worker's lines up to 2 minutes after it, warnings included (a failure is one).
    assert found[0].link == (
        "/logs?service=worker&severity=critical&severity=error&severity=warning"
        "&since=all&before=2026-12-05T11%3A32%3A00%2B00%3A00"
    )


def test_email_card_unreadable_when_database_is_down() -> None:
    assert cards.email_card(None, NOW).state == "problem"


# ---------------------------------------------------------------------------
# Performance data (telemetry collector), row 81
# ---------------------------------------------------------------------------


def _telemetry(ready: bool = True, changed_minutes_ago: int | None = 3) -> TelemetryInfo:
    changed = None if changed_minutes_ago is None else NOW - timedelta(minutes=changed_minutes_ago)
    return TelemetryInfo(ready=ready, sent_total=1234, sent_changed_at=changed)


def test_telemetry_card_ok_when_ready_and_sending() -> None:
    card = cards.telemetry_card(_telemetry(), NOW)
    assert card.title == "Performance data"
    assert card.state == "ok"
    assert card.findings == []
    assert card.as_of == NOW and card.lines


def test_telemetry_card_down_when_not_ready() -> None:
    card = cards.telemetry_card(_telemetry(ready=False), NOW)
    assert card.state == "problem"
    assert [f.code for f in card.findings] == ["down"]


def test_telemetry_card_down_when_unreadable() -> None:
    card = cards.telemetry_card(None, NOW)
    assert card.state == "problem"
    assert [f.code for f in card.findings] == ["down"]


def test_telemetry_not_sending_at_15_minutes_ok_at_14() -> None:
    assert cards.telemetry_card(_telemetry(changed_minutes_ago=14), NOW).state == "ok"
    card = cards.telemetry_card(_telemetry(changed_minutes_ago=15), NOW)
    assert card.state == "problem"
    assert [f.code for f in card.findings] == ["not-sending"]


def test_telemetry_unknown_change_time_is_not_an_alarm() -> None:
    """Redis unreadable: the card still renders, without a not-sending finding."""
    card = cards.telemetry_card(_telemetry(changed_minutes_ago=None), NOW)
    assert card.state == "ok"
    assert ("Last change in sent data", "unknown") in card.lines


def test_telemetry_down_does_not_also_say_not_sending() -> None:
    card = cards.telemetry_card(_telemetry(ready=False, changed_minutes_ago=60), NOW)
    assert [f.code for f in card.findings] == ["down"]
