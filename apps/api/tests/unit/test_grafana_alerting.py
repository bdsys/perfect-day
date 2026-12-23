"""The Grafana alerting kept in the repo (row 81 follow-on, deploy/grafana/alerting/) and the
script that applies it (scripts/grafana/apply.py).

Design: docs/superpowers/specs/2026-12-23-row-81-alerts-and-apm-design.md. Andrew's rules:
down for 5 minutes texts and emails, texts never between 21:00 and 09:00 Pacific, slow and
errors email only. Nothing personal (addresses, numbers, keys) is kept in these files."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
ALERTING = ROOT / "deploy" / "grafana" / "alerting"


def _apply_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "grafana_apply", ROOT / "scripts" / "grafana" / "apply.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


apply = _apply_module()


def _load(name: str) -> Any:
    return json.loads((ALERTING / name).read_text())


def _rules() -> dict[str, dict[str, Any]]:
    return {r["uid"]: r for r in _load("rules.json")["rules"]}


def test_every_file_parses_and_cross_checks() -> None:
    files = apply.plan()
    assert files["rules"]["folderUid"] == "perfect-day"


@pytest.mark.parametrize(
    "path", sorted((ROOT / "deploy" / "grafana").rglob("*.json")), ids=lambda p: p.name
)
def test_nothing_personal_or_secret_in_the_files(path: Path) -> None:
    text = path.read_text()
    assert "@" not in text, "no email address in the repo: apply.py fills $ALERT_EMAIL"
    assert not re.search(r"glsa_|glc_|eyJr|\+1\d{10}|/integrations/v1/", text), (
        "no key, phone number or IRM link"
    )


def test_texts_are_muted_from_nine_at_night_to_nine_in_the_morning_pacific() -> None:
    (night,) = _load("mute-timings.json")
    assert night["name"] == "night"
    (interval,) = night["time_intervals"]
    assert interval["location"] == "America/Los_Angeles"
    assert interval["times"] == [
        {"start_time": "21:00", "end_time": "24:00"},
        {"start_time": "00:00", "end_time": "09:00"},
    ]
    assert set(interval) == {"times", "location"}, "every day of the week"


def test_contact_points_take_their_addresses_at_apply_time() -> None:
    points = {p["uid"]: p for p in _load("contact-points.json")}
    assert points["pd-email"]["type"] == "email"
    assert points["pd-email"]["settings"]["addresses"] == "$ALERT_EMAIL"
    assert points["pd-text"]["type"] == "oncall"
    assert points["pd-text"]["settings"]["url"] == "$IRM_INTEGRATION_URL"
    assert points["pd-text"]["disableResolveMessage"] is True, "recovery by email only"


def test_page_alerts_email_always_and_text_by_day_only() -> None:
    routes = _load("policy.json")["routes"]
    page = [r for r in routes if r["object_matchers"] == [["notify", "=", "page"]]]
    assert [
        (r["receiver"], r.get("continue", False), r.get("mute_time_intervals", [])) for r in page
    ] == [
        ("pd-email", True, []),
        ("pd-text", False, ["night"]),
    ]
    email = [r for r in routes if r["object_matchers"] == [["notify", "=", "email"]]]
    assert [(r["receiver"], r.get("mute_time_intervals", [])) for r in email] == [("pd-email", [])]
    assert all(r["receiver"] in apply.OUR_RECEIVERS for r in routes)


def test_rules_say_who_is_told_and_how_quietly() -> None:
    rules = _rules()
    assert {uid: r["labels"]["notify"] for uid, r in rules.items()} == {
        "pd-website-down": "page",
        "pd-api-down": "page",
        "pd-slow": "email",
        "pd-api-errors": "email",
        "pd-nuc-silent": "email",
    }
    assert rules["pd-website-down"]["for"] == rules["pd-api-down"]["for"] == "5m"
    # Missing data means trouble for checks and host numbers; for traffic it means a quiet night.
    assert {uid: r["noDataState"] for uid, r in rules.items()} == {
        "pd-website-down": "Alerting",
        "pd-api-down": "Alerting",
        "pd-slow": "OK",
        "pd-api-errors": "OK",
        "pd-nuc-silent": "Alerting",
    }
    for rule in rules.values():
        assert rule["condition"] == "C"
        assert {q["refId"] for q in rule["data"]} == {"A", "C"}
        assert (
            rule["annotations"]["summary"]
            and rule["annotations"]["dashboard"] == "/d/pd-at-a-glance"
        )


def test_down_needs_every_probe_failing() -> None:
    for uid, job in (("pd-website-down", "website"), ("pd-api-down", "api")):
        query = next(q for q in _rules()[uid]["data"] if q["refId"] == "A")["model"]["expr"]
        assert query.startswith("max by (job) (") and f'job="{job}"' in query


def test_merged_policy_keeps_the_stacks_root_and_other_routes() -> None:
    ours = _load("policy.json")["routes"]
    theirs = {"receiver": "grafana-insight-processor", "object_matchers": [["x", "=", "y"]]}
    current = {"receiver": "empty", "group_by": ["grafana_folder", "alertname"], "routes": [theirs]}
    once = apply.merged_policy(current, ours)
    assert once["receiver"] == "empty" and once["group_by"] == current["group_by"]
    assert once["routes"] == ours + [theirs]
    assert apply.merged_policy(once, ours) == once, "applying again changes nothing"


def test_fill_replaces_only_known_placeholders() -> None:
    value = {"a": "$ALERT_EMAIL", "b": ["$OTHER", "plain"], "c": 3}
    assert apply.fill(value, {"ALERT_EMAIL": "x"}) == {"a": "x", "b": ["$OTHER", "plain"], "c": 3}


def test_dry_run_needs_no_token(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GRAFANA_ADMIN_TOKEN", raising=False)
    assert apply.main(["--dry-run"]) == 0
    assert "nothing sent" in capsys.readouterr().out


def test_outside_checks_fit_the_free_tier_and_feed_the_down_rules() -> None:
    checks = json.loads((ROOT / "deploy" / "grafana" / "synthetic" / "checks.json").read_text())
    assert {c["job"]: c["target"] for c in checks} == {
        "website": "https://perfectday.andrewlass.com/",
        "api": "https://perfectday-api.andrewlass.com/readyz",
    }
    for check in checks:
        assert len(check["probe_names"]) == 2, "two probes, so one probe's trouble is not an outage"
        assert check["frequency"] == 120_000
    assert apply.executions_per_month(checks) == 86_400 <= apply.FREE_EXECUTIONS


class _FakeIrm:
    """Just enough of Grafana and the IRM API for ensure_text_rules: who the Admin is,
    who IRM knows, and Andrew's notification steps. Records every POST."""

    def __init__(self, rules: list[dict[str, Any]], irm_emails: tuple[str, ...]) -> None:
        self.rules = rules
        self.irm_emails = irm_emails
        self.posts: list[dict[str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **_: Any) -> Any:
        if path == "/api/org/users":
            return [
                {"login": "andrew", "role": "Admin", "email": "admin@example.test"},
                {"login": "sa-1-claude", "role": "Admin", "email": "sa@example.test"},
            ]
        if path == "/api/v1/users/":
            return {"results": [{"id": f"U{i}", "email": e} for i, e in enumerate(self.irm_emails)]}
        if path.startswith("/api/v1/personal_notification_rules/") and method == "GET":
            assert path.endswith("?user_id=U0")
            return {"results": self.rules}
        if path == "/api/v1/personal_notification_rules/" and method == "POST":
            self.posts.append(body)
            return body
        raise AssertionError(f"unexpected {method} {path}")


def _ensure(fake: _FakeIrm) -> None:
    apply.ensure_text_rules(fake, "https://irm.example.test/oncall", {"X-Grafana-URL": "x"})


def test_text_rules_made_for_normal_and_important_alerts() -> None:
    # IRM texts nobody when a person has no steps (the first live test, 2026-12-23).
    fake = _FakeIrm(rules=[], irm_emails=("admin@example.test",))
    _ensure(fake)
    assert fake.posts == [
        {"user_id": "U0", "type": "notify_by_sms", "important": False},
        {"user_id": "U0", "type": "notify_by_sms", "important": True},
    ]


def test_text_rules_adds_only_the_missing_one() -> None:
    have = [{"type": "notify_by_sms", "important": False}, {"type": "wait", "important": True}]
    fake = _FakeIrm(rules=have, irm_emails=("admin@example.test",))
    _ensure(fake)
    assert fake.posts == [{"user_id": "U0", "type": "notify_by_sms", "important": True}]


def test_text_rules_second_run_changes_nothing() -> None:
    have = [
        {"type": "notify_by_sms", "important": False},
        {"type": "notify_by_sms", "important": True},
    ]
    fake = _FakeIrm(rules=have, irm_emails=("admin@example.test",))
    _ensure(fake)
    assert fake.posts == []


def test_text_rules_refuses_when_the_admin_is_not_in_irm() -> None:
    fake = _FakeIrm(rules=[], irm_emails=("someone-else@example.test",))
    with pytest.raises(apply.ApplyError, match="not an IRM user"):
        _ensure(fake)
    assert fake.posts == []
