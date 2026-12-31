"""The Grafana alerting kept in the repo (row 81 follow-on, deploy/grafana/alerting/) and the
script that applies it (scripts/grafana/apply.py).

Design: docs/superpowers/specs/2026-12-23-row-81-alerts-and-apm-design.md. Andrew's rules:
down for 5 minutes texts and emails, texts never between 21:00 and 09:00 Pacific, slow and
errors email only. Nothing personal (addresses, numbers, keys) is kept in these files."""

from __future__ import annotations

import base64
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


# The web firewall (row 161).
FIREWALL = (
    "pd-firewall-down",
    "pd-firewall-rules-old",
    "pd-firewall-rules-newer",
    "pd-firewall-busy",
    "pd-firewall-slow",
)


def test_stale_firewall_rules_alert_after_seven_days_or_if_they_never_updated() -> None:
    expr = _rules()["pd-firewall-rules-old"]["data"][0]["model"]["expr"]
    assert expr == (
        "max(((time() - pd_firewall_rules_last_success_timestamp_seconds) > bool 604800)"
        " or (1 - pd_firewall_rules_ok))"
    )


def test_rules_say_who_is_told_and_how_quietly() -> None:
    rules = _rules()
    assert {uid: r["labels"]["notify"] for uid, r in rules.items()} == {
        "pd-website-down": "page",
        "pd-api-down": "page",
        "pd-slow": "email",
        "pd-api-errors": "email",
        "pd-nuc-silent": "email",
        **dict.fromkeys(NUC_HEALTH, "email"),
        "pd-real-visitor-failing": "email",
        "pd-ai-failing": "email",
        "pd-uploads-failing": "email",
        "pd-guest-uploads-failing": "email",
        **dict.fromkeys(FIREWALL, "email"),
    }
    assert rules["pd-website-down"]["for"] == rules["pd-api-down"]["for"] == "5m"
    # Missing data means trouble for checks and host numbers; for traffic it means a quiet night.
    assert {uid: r["noDataState"] for uid, r in rules.items()} == {
        "pd-website-down": "Alerting",
        "pd-api-down": "Alerting",
        "pd-slow": "OK",
        "pd-api-errors": "OK",
        "pd-nuc-silent": "Alerting",
        # The NUC's own numbers: "NUC silent" already tells of none at all. Backups are the
        # exception: no backup numbers while the host's still come means the file is gone.
        **dict.fromkeys(NUC_HEALTH, "OK"),
        "pd-backup-problem": "Alerting",
        # A failed run still reports probe_success 0, so no data only means no run yet: a
        # new check would otherwise alert at once (final review I1). "Website down" and
        # "API down" tell of the probes themselves going quiet.
        "pd-real-visitor-failing": "OK",
        # No AI calls in an hour is a quiet hour (row 135).
        "pd-ai-failing": "OK",
        # So is an hour with no uploads.
        "pd-uploads-failing": "OK",
        "pd-guest-uploads-failing": "OK",
        # No numbers only means the release with CrowdSec isn't out, or was rolled back.
        **dict.fromkeys(FIREWALL, "OK"),
    }
    # Each email links where to look: At a glance, or Overview's row for AI and for uploads.
    dashboards = dict.fromkeys(
        ("pd-ai-failing", "pd-uploads-failing", "pd-guest-uploads-failing"), "/d/pd-overview"
    ) | dict.fromkeys(FIREWALL, "/d/pd-components")
    for uid, rule in rules.items():
        assert rule["condition"] == "C"
        assert {q["refId"] for q in rule["data"]} == {"A", "C"}
        assert rule["annotations"]["summary"]
        assert rule["annotations"]["dashboard"] == dashboards.get(uid, "/d/pd-at-a-glance")


# Row 134: the NUC failing slowly, before the site goes down. Email only.
NUC_HEALTH = (
    "pd-disk-filling",
    "pd-memory-low",
    "pd-nuc-hot",
    "pd-nuc-restarted",
    "pd-backup-problem",
    "pd-deploy-failed",
    "pd-worker-stopped",
)


def _query(uid: str) -> str:
    return next(q for q in _rules()[uid]["data"] if q["refId"] == "A")["model"]["expr"]


def _threshold(uid: str) -> tuple[str, float]:
    cond = next(q for q in _rules()[uid]["data"] if q["refId"] == "C")["model"]
    evaluator = cond["conditions"][0]["evaluator"]
    return evaluator["type"], evaluator["params"][0]


def test_nuc_health_rules_watch_the_right_numbers() -> None:
    rules = _rules()
    expected = {
        # (what the query must read, comparison, threshold, how long it must last)
        "pd-disk-filling": ("node_filesystem_avail_bytes", "gt", 0.85, "15m"),
        "pd-memory-low": ("node_memory_MemAvailable_bytes", "lt", 500_000_000, "15m"),
        "pd-nuc-hot": ("node_hwmon_temp_celsius", "gt", 90, "10m"),
        "pd-nuc-restarted": ("node_boot_time_seconds", "lt", 1200, "0s"),
        "pd-backup-problem": ("pd_backup_ok", "gt", 0, "0s"),
        "pd-deploy-failed": ("pd_deploy_ok", "lt", 1, "0s"),
        "pd-worker-stopped": ("flower_task_runtime_seconds_count", "lt", 1, "0s"),
    }
    for uid, (metric, kind, value, lasting) in expected.items():
        assert metric in _query(uid), uid
        assert _threshold(uid) == (kind, value), uid
        assert rules[uid]["for"] == lasting, uid
    # A copy on the NAS more than 26 hours old: one nightly run missed, with slack.
    assert "pd_backup_last_nas_success_timestamp_seconds" in _query("pd-backup-problem")
    assert "> bool 93600" in _query("pd-backup-problem")


def test_rules_that_alert_on_no_data_return_a_number_when_all_is_well() -> None:
    # A filtering comparison (`x > 1`) returns nothing when all is well, and to a rule whose
    # missing data means trouble, nothing is an alert: "Backup problem" fired on its first
    # evaluation on 2026-12-23 with a good backup. Such rules compare with `bool` instead.
    for uid, rule in _rules().items():
        if rule["noDataState"] != "Alerting":
            continue
        query = _query(uid)
        assert not re.search(r"(>|<|==|!=|>=|<=) (?!bool)", query), (uid, query)


def test_the_numbers_the_backup_and_deploy_rules_read_are_written_by_the_nuc() -> None:
    written = (ROOT / "scripts" / "nuc" / "lib" / "status.sh").read_text()
    for uid in ("pd-backup-problem", "pd-deploy-failed"):
        for name in re.findall(r"pd_[a-z_]+", _query(uid)):
            assert f'"{name}"' in written, name


def test_failed_uploads_email_at_six_tries_and_over_a_fifth() -> None:
    """Andrew, 2026-12-30: for people signed in the app sends a cut-off photo again 5 times,
    so 6 failed tries is one photo that never got through. 3 of 313, as that day, is no
    email."""
    failed = 'pd_photo_uploads_total{sender="account",outcome=~"cut_off|error"}'
    tries = 'pd_photo_uploads_total{sender="account"}'
    assert _query("pd-uploads-failing") == (
        f"(sum(increase({failed}[1h])) / sum(increase({tries}[1h])) "
        f"and round(sum(increase({failed}[1h]))) >= 6) or vector(0)"
    )
    assert _threshold("pd-uploads-failing") == ("gt", 0.2)
    queue = (ROOT / "apps" / "web" / "src" / "lib" / "photoUploadQueue.ts").read_text()
    pauses = re.search(r"RETRY_PAUSES_MS = \[([^\]]+)\]", queue)
    assert pauses and len(pauses[1].split(",")) == 5, "retries changed: is 6 still right?"


def test_two_failed_guest_uploads_in_an_hour_are_an_email() -> None:
    """Andrew, 2026-12-30: the guest page does not send a cut-off photo again, so each failure
    can be a lost photo, whatever the share. One is often a guest closing the page."""
    failed = 'pd_photo_uploads_total{sender="guest",outcome=~"cut_off|error"}'
    assert _query("pd-guest-uploads-failing") == (
        f"round(sum(increase({failed}[1h]))) or vector(0)"
    )
    assert _threshold("pd-guest-uploads-failing") == ("gt", 1)


def test_the_worker_rule_watches_a_task_beat_runs_every_five_minutes() -> None:
    # Six runs in the rule's 30 minutes: none at all means beat, the worker or Redis stopped.
    query = _query("pd-worker-stopped")
    assert 'task="app.workers.beat_tasks.dispatch_due_scans"' in query and "[30m]" in query
    assert "or vector(0)" in query  # no runs at all is a zero, not missing data
    schedule = (ROOT / "apps" / "api" / "app" / "workers" / "celery_app.py").read_text()
    entry = schedule.split('"dispatch-due-scans": {', 1)[1].split("}", 1)[0]
    assert '"app.workers.beat_tasks.dispatch_due_scans"' in entry
    assert '"schedule": 300,' in entry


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
    out = capsys.readouterr().out
    assert "nothing sent" in out
    assert "  slo: 1\n" in out


SYNTHETIC = ROOT / "deploy" / "grafana" / "synthetic"


def _checks() -> list[dict[str, Any]]:
    return json.loads((SYNTHETIC / "checks.json").read_text())


def test_outside_checks_fit_the_free_tier_and_feed_the_down_rules() -> None:
    checks = [c for c in _checks() if "script_file" not in c]
    assert {c["job"]: c["target"] for c in checks} == {
        "website": "https://perfectday.andrewlass.com/",
        "api": "https://perfectday-api.andrewlass.com/readyz",
    }
    for check in checks:
        assert len(check["probe_names"]) == 2, "two probes, so one probe's trouble is not an outage"
        assert check["frequency"] == 120_000
    assert apply.executions_per_month(checks) == 86_400 <= apply.FREE_EXECUTIONS
    # The browser check is billed separately: it adds nothing to the API runs.
    assert apply.executions_per_month(_checks()) == 86_400


# --- The real-visitor browser check (row 135) ------------------------------------------


def _real_visitor() -> dict[str, Any]:
    return next(c for c in _checks() if c["job"] == "real-visitor")


def test_browser_check_runs_fit_the_free_allowance() -> None:
    assert apply.browser_executions_per_month(_checks()) == 5_760 <= apply.FREE_BROWSER_EXECUTIONS


def test_real_visitor_check_is_a_browser_check_from_both_probes() -> None:
    check = _real_visitor()
    assert check["target"] == "https://perfectday.andrewlass.com/login"
    assert check["probe_names"] == ["Oregon", "NorthVirginia"]
    assert (check["frequency"], check["timeout"]) == (900_000, 60_000)
    body = apply.check_body(check, SYNTHETIC)
    assert "probe_names" not in body and "script_file" not in body
    script = base64.b64decode(body["settings"]["browser"]["script"]).decode()
    assert script == (SYNTHETIC / "real-visitor.js").read_text()


def test_the_script_signs_in_with_the_secret_and_waits_for_the_photo() -> None:
    script = (SYNTHETIC / "real-visitor.js").read_text()
    assert "secrets.get('pd-real-visitor-password')" in script
    assert "'real-visitor-check@example.com'" in script
    assert "ul.photo-grid img.thumbnail" in script
    assert "LIMIT_MS = 30000" in script
    # It signs out afterwards, through the account menu, so each run's session is ended
    # rather than left for 30 days (final review I3).
    assert "getByRole('button', { name: 'Account menu' })" in script
    assert "getByRole('menuitem', { name: 'Sign out' })" in script
    # The test account's address is the only address in it: no real person's.
    assert re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", script) == ["real-visitor-check@example.com"]


def test_real_visitor_rule_waits_for_both_probes_for_35_minutes() -> None:
    rule = _rules()["pd-real-visitor-failing"]
    assert _query("pd-real-visitor-failing") == (
        'max by (job) (max_over_time(probe_success{job="real-visitor"}[35m]))'
    )
    assert _threshold("pd-real-visitor-failing") == ("lt", 1)
    assert rule["for"] == "0s"
    assert rule["labels"] == {"notify": "email", "app": "perfect-day"}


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


class _FakeAccounts:
    """Just enough of Grafana's service-account and access-control API for
    deploy_marker_env. `accounts` and `tokens` are what already exists."""

    WRITER = {"uid": "writer-uid", "name": "fixed:annotations:writer"}

    def __init__(
        self,
        accounts: list[dict[str, Any]],
        roles: list[dict[str, Any]] | None = None,
        tokens: list[dict[str, Any]] | None = None,
    ) -> None:
        self.url = "https://stack.grafana.example.test"
        self.accounts = accounts
        self.roles = roles or []
        self.tokens = tokens or []
        self.calls: list[tuple[str, str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **_: Any) -> Any:
        self.calls.append((method, path, body))
        if method == "GET" and path.startswith("/api/serviceaccounts/search"):
            return {"serviceAccounts": self.accounts}
        if method == "POST" and path == "/api/serviceaccounts":
            account = {"id": 7, "name": body["name"], "role": body["role"]}
            self.accounts.append(account)
            return account
        if method == "PATCH" and path == "/api/serviceaccounts/7":
            self.accounts[0]["role"] = body["role"]
            return self.accounts[0]
        if method == "GET" and path == "/api/access-control/roles":
            return [{"uid": "reader-uid", "name": "fixed:annotations:reader"}, self.WRITER]
        if method == "GET" and path == "/api/access-control/users/7/roles":
            return self.roles
        if method == "POST" and path == "/api/access-control/users/7/roles":
            self.roles.append(self.WRITER)
            return {}
        if method == "GET" and path == "/api/serviceaccounts/7/tokens":
            return self.tokens
        if method == "POST" and path == "/api/serviceaccounts/7/tokens":
            new = {"id": 99, "name": body["name"], "key": "glsa_new_key"}
            self.tokens.append({"id": 99, "name": body["name"]})
            return new
        if method == "DELETE" and path.startswith("/api/serviceaccounts/7/tokens/"):
            return {}
        raise AssertionError(f"unexpected {method} {path}")


def test_deploy_marker_makes_an_annotations_only_account() -> None:
    fake = _FakeAccounts(accounts=[])
    env = apply.deploy_marker_env(fake)
    assert (
        "POST",
        "/api/serviceaccounts",
        {"name": "pd-nuc-deploy-marks", "role": "None"},
    ) in fake.calls
    assert (
        "POST",
        "/api/access-control/users/7/roles",
        {"roleUid": "writer-uid", "global": False},
    ) in fake.calls
    assert (
        env == "GRAFANA_URL=https://stack.grafana.example.test\nGRAFANA_MARK_TOKEN=glsa_new_key\n"
    )


def test_deploy_marker_rerun_rotates_the_key_and_keeps_the_account() -> None:
    account = {"id": 7, "name": "pd-nuc-deploy-marks", "role": "None"}
    fake = _FakeAccounts(
        accounts=[account], roles=[_FakeAccounts.WRITER], tokens=[{"id": 3, "name": "old"}]
    )
    apply.deploy_marker_env(fake)
    methods = [(m, p) for m, p, _ in fake.calls]
    assert ("POST", "/api/serviceaccounts") not in methods
    assert ("POST", "/api/access-control/users/7/roles") not in methods
    assert ("DELETE", "/api/serviceaccounts/7/tokens/3") in methods
    assert ("DELETE", "/api/serviceaccounts/7/tokens/99") not in methods


def test_deploy_marker_takes_back_any_wider_role() -> None:
    fake = _FakeAccounts(accounts=[{"id": 7, "name": "pd-nuc-deploy-marks", "role": "Editor"}])
    apply.deploy_marker_env(fake)
    assert ("PATCH", "/api/serviceaccounts/7", {"role": "None"}) in fake.calls


def test_deploy_marker_never_prints_the_key_to_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apply.sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("GRAFANA_URL", "https://stack.grafana.example.test")
    monkeypatch.setenv("GRAFANA_ADMIN_TOKEN", "x")
    assert apply.main(["deploy-marker"]) == 1


class _FakeSecrets:
    """Just enough of Grafana for put_secret: its namespace, and secure values by name."""

    def __init__(self, existing: bool) -> None:
        self.existing = existing
        self.sent: list[tuple[str, str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **kw: Any) -> Any:
        if path == "/api/frontend/settings":
            return {"namespace": "stacks-1"}
        self.sent.append((method, path, body))
        if method == "GET":
            if not self.existing:
                assert kw.get("ok_missing")
                return None
            return {"metadata": {"name": "pd-real-visitor-password", "resourceVersion": "7"}}
        return {}


@pytest.mark.parametrize("existing", [False, True], ids=["new", "replaced"])
def test_the_check_password_goes_to_a_secret_only_synthetic_monitoring_reads(
    existing: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _FakeSecrets(existing)

    apply.put_secret(fake, "pd-real-visitor-password", "s3cret-value")  # type: ignore[arg-type]

    method, path, body = fake.sent[-1]
    base = "/apis/secret.grafana.app/v1beta1/namespaces/stacks-1/securevalues"
    if existing:
        assert (method, path) == ("PUT", f"{base}/pd-real-visitor-password")
        assert body["metadata"]["resourceVersion"] == "7"
    else:
        assert (method, path) == ("POST", base)
    assert body["metadata"]["name"] == "pd-real-visitor-password"
    assert body["spec"]["value"] == "s3cret-value"
    assert body["spec"]["decrypters"] == ["synthetic-monitoring"]
    out = capsys.readouterr().out
    assert "s3cret-value" not in out
    assert out == f"  the check's password: {'replaced' if existing else 'stored'} in Grafana\n"


def test_the_secret_step_refuses_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    assert apply.main(["real-visitor-secret"]) == 1


def test_ai_failing_rule_needs_three_calls_and_half_failing() -> None:
    rule = _rules()["pd-ai-failing"]
    query = next(q for q in rule["data"] if q["refId"] == "A")["model"]["expr"]
    assert 'outcome!="answered"' in query and ">= 3" in query and "or vector(0)" in query
    assert _threshold("pd-ai-failing") == ("gt", 0.5)
    assert rule["labels"] == {"notify": "email", "app": "perfect-day"}
    assert rule["noDataState"] == "OK" and rule["for"] == "0s"
    assert rule["annotations"]["dashboard"] == "/d/pd-overview"


# --- Uptime target (row 135 item 3): a Grafana SLO kept in deploy/grafana/slo/ -----------

SLO_FILE = ROOT / "deploy" / "grafana" / "slo" / "api-uptime.json"
SLO_API = "/api/plugins/grafana-slo-app/resources/v1/slo"


def _slo() -> dict[str, Any]:
    return json.loads(SLO_FILE.read_text())


def _labels(items: list[dict[str, str]]) -> dict[str, str]:
    return {i["key"]: i["value"] for i in items}


def test_uptime_target_is_the_one_andrew_approved() -> None:
    slo = _slo()
    # 14 days, not 28: the free plan keeps metrics 14 days (grafana.com/pricing, 2026-12-24).
    assert slo["objectives"] == [{"value": 0.995, "window": "14d"}]
    assert "uuid" not in slo, "the stack assigns it"
    ratio = slo["query"]["ratio"]
    assert slo["query"]["type"] == "ratio" and ratio["groupByLabels"] == []
    good = ratio["successMetric"]["prometheusMetric"]
    total = ratio["totalMetric"]["prometheusMetric"]
    for expr in (good, total):
        assert 'service_name="api"' in expr
        assert 'http_route!~"/readyz|/healthz"' in expr
        assert 'http_request_method!="OPTIONS"' in expr
    assert good.startswith("http_server_request_duration_seconds_bucket{")
    assert 'le="1"' in good and 'http_response_status_code!~"5.."' in good
    assert total.startswith("http_server_request_duration_seconds_count{")
    assert "le=" not in total and "status_code" not in total


def test_uptime_alerts_follow_our_routes() -> None:
    alerting = _slo()["alerting"]
    assert _labels(alerting["labels"]) == {"app": "perfect-day"}
    assert alerting["advancedOptions"]["minFailures"] == 10
    assert _labels(alerting["fastBurn"]["labels"]) == {"notify": "page"}
    assert _labels(alerting["slowBurn"]["labels"]) == {"notify": "email"}
    routes = _load("policy.json")["routes"]
    routed = {m[2] for r in routes for m in r["object_matchers"] if m[0] == "notify"}
    assert {"page", "email"} <= routed


class _FakeSlo:
    """The SLO plugin's API: a list of SLOs; records every write."""

    def __init__(self, slos: list[dict[str, Any]], reply: dict[str, Any] | None = None) -> None:
        self.slos = slos
        self.reply = {"uuid": "new-uuid", "message": "ok"} if reply is None else reply
        self.writes: list[tuple[str, str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **_: Any) -> Any:
        if method == "GET" and path == SLO_API:
            return {"slos": self.slos}
        if method in ("POST", "PUT") and path.startswith(SLO_API):
            self.writes.append((method, path, body))
            return self.reply if method == "POST" else {"message": "ok"}
        raise AssertionError(f"unexpected {method} {path}")


def test_apply_slo_creates_when_missing() -> None:
    fake = _FakeSlo([{"uuid": "other", "name": "Someone else's"}])
    apply.apply_slos(fake, [_slo()])
    assert len(fake.writes) == 1
    method, path, body = fake.writes[0]
    assert (method, path) == ("POST", SLO_API) and "uuid" not in body


def test_apply_slo_updates_the_one_with_its_name() -> None:
    fake = _FakeSlo([{"uuid": "abc123", "name": _slo()["name"]}])
    apply.apply_slos(fake, [_slo()])
    assert len(fake.writes) == 1
    method, path, body = fake.writes[0]
    assert (method, path) == ("PUT", f"{SLO_API}/abc123") and body["uuid"] == "abc123"


def test_apply_slo_refuses_two_with_the_same_name() -> None:
    name = _slo()["name"]
    fake = _FakeSlo([{"uuid": "a", "name": name}, {"uuid": "b", "name": name}])
    with pytest.raises(apply.ApplyError, match=name):
        apply.apply_slos(fake, [_slo()])
    assert fake.writes == []


def test_apply_slo_needs_a_uuid_back() -> None:
    fake = _FakeSlo([], reply={"message": "ok"})
    with pytest.raises(apply.ApplyError, match="uuid"):
        apply.apply_slos(fake, [_slo()])
