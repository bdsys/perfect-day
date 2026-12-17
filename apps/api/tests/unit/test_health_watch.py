"""Needs attention on the admin home page (tracker row 115): what is wrong, since when,
errors in the last hour, a silent log collector, and "All good"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.admin.cards import Card
from app.admin.health_watch import attention, items_from_cards, read_since, record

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


def _site(worker: str = "up", note: str | None = None, state: str = "ok") -> Card:
    lines = [("Deployed", "abc1234, 2 h ago (ok)"), ("API", "up"), ("Web", "up"),
             ("Worker", worker), ("Beat", "up")]  # fmt: skip
    if worker == "down":
        state = "problem"
    return Card("Site", state, NOW, lines, note)  # type: ignore[arg-type]


def _ok(title: str) -> Card:
    return Card(title, "ok", NOW, [])


def test_items_name_each_card_and_each_site_service():
    items = items_from_cards([_ok("Backups"), _site(worker="down")])
    assert items["backups"] == ("ok", "")
    assert items["site:worker"] == ("problem", "Worker down")
    assert items["site:api"] == ("ok", "")


def test_a_state_change_sets_since_and_the_same_state_keeps_it():
    r = _Hashes()
    first = record(r, {"site:worker": ("ok", "")}, NOW - timedelta(hours=1))
    assert first["site:worker"] == NOW - timedelta(hours=1)
    same = record(r, {"site:worker": ("ok", "")}, NOW - timedelta(minutes=30))
    assert same["site:worker"] == NOW - timedelta(hours=1)
    down = record(r, {"site:worker": ("problem", "Worker down")}, NOW - timedelta(minutes=3))
    assert down["site:worker"] == NOW - timedelta(minutes=3)
    assert read_since(r)["site:worker"] == ("problem", NOW - timedelta(minutes=3))


def test_worker_down_shows_with_its_since():
    since = {"site:worker": ("problem", NOW - timedelta(minutes=3))}
    out = attention([_site(worker="down")], since, errors_last_hour=0,
                    newest_log=NOW - timedelta(minutes=1), now=NOW)  # fmt: skip
    assert [(a.text, a.since) for a in out] == [("Site: Worker down", NOW - timedelta(minutes=3))]


def test_a_card_problem_with_a_note_is_listed():
    card = Card("Storage", "problem", NOW, [], note="Can't read Garage's admin API.")
    out = attention([card], {}, errors_last_hour=0, newest_log=NOW, now=NOW)
    assert [a.text for a in out] == ["Storage: Can't read Garage's admin API."]


def test_a_warning_card_without_a_note_is_listed():
    out = attention([Card("Backups", "warning", NOW, [])], {}, 0, NOW, NOW)
    assert [a.text for a in out] == ["Backups: needs a look (warning)"]


def test_errors_in_the_last_hour_link_to_the_logs():
    out = attention([_ok("Site")], {}, errors_last_hour=3, newest_log=NOW, now=NOW)
    assert [(a.text, a.link) for a in out] == [("3 errors in the last hour", "/logs?since=1h")]
    one = attention([_ok("Site")], {}, errors_last_hour=1, newest_log=NOW, now=NOW)
    assert one[0].text == "1 error in the last hour"


def test_a_silent_collector_shows_minutes():
    out = attention([_ok("Site")], {}, 0, newest_log=NOW - timedelta(minutes=20), now=NOW)
    assert [a.text for a in out] == ["No new log lines for 20 min"]
    fine = attention([_ok("Site")], {}, 0, newest_log=NOW - timedelta(minutes=14), now=NOW)
    assert fine == []


def test_unreadable_logs():
    out = attention([_ok("Site")], {}, errors_last_hour=None, newest_log=None, now=NOW)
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
    assert [(a.text, a.since) for a in out] == [("Site: Worker down", None)]
