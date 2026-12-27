"""Needs attention on the admin home page (tracker row 115): what is wrong, since when,
errors in the last 24 hours (row 120), a silent log collector, and "All good"."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.admin import cards
from app.admin.cards import Card
from app.admin.health_watch import ago_text, attention, items_from_cards, read_since, record

NOW = datetime(2026, 12, 17, 21, 11, tzinfo=UTC)


class _Hashes:
    """The two Redis hash calls the watcher uses, in memory."""

    def __init__(self) -> None:
        self.h: dict[str, dict[bytes, bytes]] = {}

    def hgetall(self, key: str) -> dict[bytes, bytes]:
        return dict(self.h.get(key, {}))

    def hset(self, key: str, mapping: dict[str, str]) -> int:
        self.h.setdefault(key, {}).update({k.encode(): v.encode() for k, v in mapping.items()})
        return len(mapping)


DEPLOY = {"commit": "abc1234def", "finished_at": (NOW - timedelta(hours=2)).isoformat(),
          "result": "ok"}  # fmt: skip
CERT = date(2027, 11, 16)
WORKER_DOWN = "Site: Worker is down. Check: docker compose --profile nuc ps worker."


def _site(worker: str = "up") -> Card:
    probes = {"api": True, "web": True, "worker": worker == "up", "beat": True}
    return cards.site_card(DEPLOY, probes, CERT, NOW)


GOOD_DELETIONS = {"result": "ok", "records": 1, "last_copy": NOW.isoformat()}


def _ok(title: str) -> Card:
    return Card(title, "ok", NOW, [])


def test_items_name_each_finding():
    """Row 117: one item per reason, so each has its own "since"."""
    backups = cards.backups_card(None, None, None, NOW, GOOD_DELETIONS)
    items = items_from_cards([backups, _site(worker="down")])
    assert items["backups:unreadable"] == ("problem", "Can't read backup-status.json.")
    assert items["site:worker"][0] == "problem"
    assert "site:api" not in items


def test_a_state_change_sets_since_and_the_same_state_keeps_it():
    r = _Hashes()
    first = record(r, {"site:worker": ("ok", "")}, NOW - timedelta(hours=1))
    assert first["site:worker"] == NOW - timedelta(hours=1)
    same = record(r, {"site:worker": ("ok", "")}, NOW - timedelta(minutes=30))
    assert same["site:worker"] == NOW - timedelta(hours=1)
    down = record(r, {"site:worker": ("problem", "Worker down")}, NOW - timedelta(minutes=3))
    assert down["site:worker"] == NOW - timedelta(minutes=3)
    assert read_since(r)["site:worker"] == ("problem", NOW - timedelta(minutes=3))


def test_an_item_that_goes_away_is_recorded_ok():
    """A finding that clears is gone from the items; its stored state must become ok, or
    the next time it fires it would inherit the old "since"."""
    r = _Hashes()
    record(r, {"site:worker": ("problem", "x")}, NOW - timedelta(days=2))
    record(r, {}, NOW - timedelta(days=1))
    assert read_since(r)["site:worker"] == ("ok", NOW - timedelta(days=1))
    again = record(r, {"site:worker": ("problem", "x")}, NOW - timedelta(minutes=2))
    assert again["site:worker"] == NOW - timedelta(minutes=2)


def test_worker_down_shows_with_its_since():
    since = {"site:worker": ("problem", NOW - timedelta(minutes=3))}
    out = attention([_site(worker="down")], since, errors=0,
                    newest_log=NOW - timedelta(minutes=1), now=NOW)  # fmt: skip
    assert [(a.text, a.since) for a in out] == [(WORKER_DOWN, NOW - timedelta(minutes=3))]


def test_each_finding_is_its_own_item_saying_what_to_do():
    card = cards.backups_card(None, None, None, NOW, GOOD_DELETIONS)
    out = attention([card], {}, errors=0, newest_log=NOW, now=NOW)
    assert [a.text for a in out] == ["Backups: Can't read backup-status.json."]


def test_no_drill_says_what_to_do_not_needs_a_look():
    status = {"result": "ok", "last_attempt": NOW.isoformat(), "last_nas_success": NOW.isoformat()}
    offsite = {"date": NOW.date().isoformat()}
    card = cards.backups_card(status, None, offsite, NOW, GOOD_DELETIONS)
    out = attention([card], {}, 0, NOW, NOW)
    assert [a.text for a in out] == [
        "Backups: No restore drill has ever been run. Run one: deploy/nuc-ops.md § B7."
    ]


def test_a_card_without_findings_still_shows_its_note():
    """Fallback only: every card rule gives a finding."""
    card = Card("Storage", "problem", NOW, [], note="Can't read Garage's admin API.")
    out = attention([card], {}, errors=0, newest_log=NOW, now=NOW)
    assert [a.text for a in out] == ["Storage: Can't read Garage's admin API."]


def test_a_finding_with_a_link_keeps_it():
    card = Card(
        "Email", "warning", NOW, [],
        findings=[cards.Finding("email-failed", "warning", "1 email failed", link="/logs?x=1")],
    )
    out = attention([card], {}, errors=0, newest_log=NOW, now=NOW)
    assert [(a.text, a.link) for a in out] == [("Email: 1 email failed", "/logs?x=1")]


LINK = "/logs?since=24h&severity=critical&severity=error&hide_known=1"


def _errors(n: int, newest: datetime) -> list:
    return attention([_ok("Site")], {}, errors=n, newest_log=NOW, now=NOW, newest_error=newest)


def test_errors_over_a_day_link_to_the_logs():
    out = _errors(3, NOW - timedelta(hours=4))
    assert [(a.text, a.link, a.state) for a in out] == [
        ("3 errors in the last 24 hours (newest 4 h ago)", LINK, "warning")
    ]
    one = _errors(1, NOW - timedelta(minutes=12))
    assert (one[0].text, one[0].state) == (
        "1 error in the last 24 hours (newest 12 min ago)",
        "problem",
    )


def test_an_error_turns_amber_after_an_hour():
    def state(minutes: int) -> str:
        return _errors(1, NOW - timedelta(minutes=minutes))[0].state

    assert (state(59), state(61)) == ("problem", "warning")


def test_an_error_from_the_future_counts_as_just_now():
    out = _errors(1, NOW + timedelta(seconds=30))
    assert (out[0].text, out[0].state) == (
        "1 error in the last 24 hours (newest 0 min ago)",
        "problem",
    )


def test_ago_text():
    gaps = [timedelta(minutes=m) for m in (-1, 12, 240, 4320)]
    assert [ago_text(g) for g in gaps] == ["0 min", "12 min", "4 h", "3 days"]


def test_a_silent_collector_shows_minutes():
    out = attention([_ok("Site")], {}, 0, newest_log=NOW - timedelta(minutes=20), now=NOW)
    assert [a.text for a in out] == ["No new log lines for 20 min"]
    fine = attention([_ok("Site")], {}, 0, newest_log=NOW - timedelta(minutes=14), now=NOW)
    assert fine == []


def test_unreadable_logs():
    out = attention([_ok("Site")], {}, errors=None, newest_log=None, now=NOW)
    assert [a.text for a in out] == ["Can't read the logs"]


def test_logs_not_collected_add_nothing():
    out = attention([_ok("Site")], {}, None, None, NOW, logs_collected=False)
    assert out == []


def test_all_ok_is_an_empty_list():
    assert attention([_ok("Backups"), _site()], {}, 0, NOW, NOW) == []


def test_a_stored_time_for_another_state_is_not_shown():
    """The watcher last saw the worker up, 6 days ago; the page now finds it down. "Down
    since 6 days ago" would be wrong: show no time until the watcher records the change."""
    since = {"site:worker": ("ok", NOW - timedelta(days=6))}
    out = attention([_site(worker="down")], since, 0, NOW, NOW)
    assert [(a.text, a.since) for a in out] == [(WORKER_DOWN, None)]
