#!/usr/bin/env python3
"""Apply the Grafana objects kept in deploy/grafana/ to the Grafana Cloud stack (row 81).

    GRAFANA_URL=https://<stack>.grafana.net GRAFANA_ADMIN_TOKEN=... \\
        python3 scripts/grafana/apply.py [--dry-run] [what ...]

what: dashboards mute-timings contact-points policy rules slo checks (default: all, in
that order). Alone instead: deploy-marker (makes the NUC's deploy-mark key), or
real-visitor-secret (stores the test account's password, read from a pipe, row 135).
--dry-run checks every file and prints what would be sent, without a token and without any
request.

Never prints the token, the alert email address or the IRM integration's link. Those two
are filled in at apply time, never kept in the repo:
  - $ALERT_EMAIL: the environment variable ALERT_EMAIL (several addresses separated by ;),
    else the email of the stack's one human Admin user (GET /api/org/users).
  - $IRM_INTEGRATION_URL: the link of the IRM integration named IRM_INTEGRATION_NAME,
    created on first run (Grafana IRM API).
Objects carry fixed uids, so running it again changes them in place.
Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GRAFANA_DIR = ROOT / "deploy" / "grafana"
ALERTING_DIR = GRAFANA_DIR / "alerting"
SYNTHETIC_FILE = GRAFANA_DIR / "synthetic" / "checks.json"
DASHBOARDS = ("at-a-glance.json", "overview.json", "components.json", "tasks.json")
FOLDER_UID = "perfect-day"
OUR_RECEIVERS = {"pd-email", "pd-text"}
IRM_INTEGRATION_NAME = "Perfect Day alerts"
IRM_CHAIN_NAME = "Perfect Day: text Andrew"
FREE_EXECUTIONS = 100_000  # synthetic API test executions a month, free tier (2026-12-23)
FREE_BROWSER_EXECUTIONS = 10_000  # browser check executions a month, free tier (2026-12-23)
SYNTHETIC_DIR = GRAFANA_DIR / "synthetic"
# The uptime target (row 135): Grafana SLO plugin objects, matched by name.
SLO_DIR = GRAFANA_DIR / "slo"
SLO_API = "/api/plugins/grafana-slo-app/resources/v1/slo"
# The real-visitor check's password (row 135): `apply.py real-visitor-secret < password`.
REAL_VISITOR_SECRET = "pd-real-visitor-password"  # noqa: S105 - the secret's name, not its value
STEPS = ("dashboards", "mute-timings", "contact-points", "policy", "rules", "slo", "checks")


class ApplyError(Exception):
    pass


def load(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ApplyError(f"{path.relative_to(ROOT)}: {exc}") from exc


class Grafana:
    def __init__(self, url: str, token: str) -> None:
        if not url.startswith("https://"):
            raise ApplyError("GRAFANA_URL must start with https://")
        self.url = url.rstrip("/")
        self._token = token

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        base: str | None = None,
        headers: dict[str, str] | None = None,
        ok_missing: bool = False,
    ) -> Any:
        url = (base or self.url) + path
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 (https only, __init__)
        request.add_header("Authorization", f"Bearer {self._token}")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                text = response.read().decode()
        except urllib.error.HTTPError as exc:
            if ok_missing and exc.code == 404:
                return None
            detail = exc.read().decode()[:300]
            raise ApplyError(
                f"{method} {urllib.parse.urlsplit(url).path}: HTTP {exc.code} {detail}"
            ) from exc
        return json.loads(text) if text.strip() else None


def fill(value: Any, secrets: dict[str, str]) -> Any:
    """Replace "$NAME" strings with secrets[NAME], anywhere in a JSON value."""
    if isinstance(value, str) and value.startswith("$") and value[1:] in secrets:
        return secrets[value[1:]]
    if isinstance(value, dict):
        return {k: fill(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, secrets) for v in value]
    return value


def merged_policy(current: dict[str, Any], ours: list[dict[str, Any]]) -> dict[str, Any]:
    """The stack's policy with our routes in place of any earlier copy of them.

    The root (receiver, grouping) and every route that is not ours stay as they are: the
    stack's own alert rules (Knowledge graph) route through the root to `empty`.
    """
    others = [r for r in current.get("routes") or [] if r.get("receiver") not in OUR_RECEIVERS]
    return {**current, "routes": ours + others}


def admin_email(grafana: Grafana) -> str:
    """The email of the stack's one human Admin user (Andrew); IRM texts this person."""
    users = grafana.call("GET", "/api/org/users")
    humans = [
        u for u in users if u.get("role") == "Admin" and not u.get("login", "").startswith("sa-")
    ]
    if len(humans) != 1:
        raise ApplyError(f"expected one human Admin user, found {len(humans)}")
    return str(humans[0]["email"])


def alert_email(grafana: Grafana) -> str:
    """Where alert emails go: ALERT_EMAIL (addresses separated by ;), else the Admin user."""
    return os.environ.get("ALERT_EMAIL") or admin_email(grafana)


def irm_integration_url(grafana: Grafana) -> str:
    """The link of our IRM integration, made (with its escalation chain) on first run."""
    settings = grafana.call("GET", "/api/plugins/grafana-irm-app/settings")
    base = settings["jsonData"]["onCallApiUrl"].rstrip("/")
    hdr = {"X-Grafana-URL": grafana.url}

    def find(path: str, name: str) -> dict[str, Any] | None:
        found = grafana.call(
            "GET", f"{path}?name={urllib.parse.quote(name)}", base=base, headers=hdr
        )
        return next((x for x in found["results"] if x["name"] == name), None)

    chain = find("/api/v1/escalation_chains/", IRM_CHAIN_NAME)
    if chain is None:
        chain = grafana.call(
            "POST",
            "/api/v1/escalation_chains/",
            {"name": IRM_CHAIN_NAME},
            base=base,
            headers=hdr,
        )
        andrew = admin_email(grafana)
        users = grafana.call("GET", "/api/v1/users/", base=base, headers=hdr)["results"]
        person = next((u for u in users if u["email"] == andrew), None)
        if person is None:
            raise ApplyError("the alert email's owner is not an IRM user")
        grafana.call(
            "POST",
            "/api/v1/escalation_policies/",
            {
                "escalation_chain_id": chain["id"],
                "type": "notify_persons",
                "persons_to_notify": [person["id"]],
            },
            base=base,
            headers=hdr,
        )
    ensure_text_rules(grafana, base, hdr)
    integration = find("/api/v1/integrations/", IRM_INTEGRATION_NAME)
    if integration is None:
        integration = grafana.call(
            "POST",
            "/api/v1/integrations/",
            {"name": IRM_INTEGRATION_NAME, "type": "grafana_alerting"},
            base=base,
            headers=hdr,
        )
    route = integration["default_route"]
    if route.get("escalation_chain_id") != chain["id"]:
        grafana.call(
            "PUT",
            f"/api/v1/routes/{route['id']}/",
            {"escalation_chain_id": chain["id"]},
            base=base,
            headers=hdr,
        )
    return str(integration["link"])


def ensure_text_rules(grafana: Grafana, base: str, hdr: dict[str, str]) -> None:
    """Andrew's IRM notification steps: a text, for normal and important alerts.

    IRM notifies nobody when a person has no steps (found 2026-12-23: the first test alert
    reached IRM and texted no one). Adds only what is missing; his phone number is his own
    setting in IRM, never here.
    """
    andrew = admin_email(grafana)
    users = grafana.call("GET", "/api/v1/users/", base=base, headers=hdr)["results"]
    person = next((u for u in users if u["email"] == andrew), None)
    if person is None:
        raise ApplyError("the Admin user is not an IRM user")
    path = f"/api/v1/personal_notification_rules/?user_id={person['id']}"
    rules = grafana.call("GET", path, base=base, headers=hdr)["results"]
    for important in (False, True):
        if not any(r["type"] == "notify_by_sms" and r["important"] is important for r in rules):
            body = {"user_id": person["id"], "type": "notify_by_sms", "important": important}
            grafana.call(
                "POST", "/api/v1/personal_notification_rules/", body, base=base, headers=hdr
            )


MARKS_ACCOUNT = "pd-nuc-deploy-marks"
MARKS_ROLE = "fixed:annotations:writer"


def deploy_marker_env(grafana: Grafana) -> str:
    """The NUC's settings file for deploy marks (scripts/nuc/lib/deploy-mark.sh).

    A service account with no basic role and only fixed:annotations:writer (create, change
    and delete organization annotations), made once; a new key every run, older keys
    deleted. Returns the file's text; main() writes it only to a pipe, never a terminal.
    """
    found = grafana.call(
        "GET", f"/api/serviceaccounts/search?query={urllib.parse.quote(MARKS_ACCOUNT)}"
    )["serviceAccounts"]
    account = next((a for a in found if a["name"] == MARKS_ACCOUNT), None)
    if account is None:
        account = grafana.call(
            "POST", "/api/serviceaccounts", {"name": MARKS_ACCOUNT, "role": "None"}
        )
    elif account.get("role") != "None":
        grafana.call("PATCH", f"/api/serviceaccounts/{account['id']}", {"role": "None"})
    sa = account["id"]
    roles = grafana.call("GET", "/api/access-control/roles")
    writer = next((r for r in roles if r["name"] == MARKS_ROLE), None)
    if writer is None:
        raise ApplyError(f"this stack has no {MARKS_ROLE} role")
    held = grafana.call("GET", f"/api/access-control/users/{sa}/roles")
    if not any(r.get("name") == MARKS_ROLE for r in held):
        grafana.call(
            "POST",
            f"/api/access-control/users/{sa}/roles",
            {"roleUid": writer["uid"], "global": False},
        )
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    new = grafana.call("POST", f"/api/serviceaccounts/{sa}/tokens", {"name": f"nuc-{stamp}"})
    for old in grafana.call("GET", f"/api/serviceaccounts/{sa}/tokens"):
        if old["id"] != new["id"]:
            grafana.call("DELETE", f"/api/serviceaccounts/{sa}/tokens/{old['id']}")
    return f"GRAFANA_URL={grafana.url}\nGRAFANA_MARK_TOKEN={new['key']}\n"


def plan() -> dict[str, Any]:
    """Every file, loaded and checked. Raises ApplyError on the first problem."""
    files: dict[str, Any] = {
        "dashboards": {
            name: load(GRAFANA_DIR / name) for name in DASHBOARDS if (GRAFANA_DIR / name).exists()
        },
        "mute-timings": load(ALERTING_DIR / "mute-timings.json"),
        "contact-points": load(ALERTING_DIR / "contact-points.json"),
        "policy": load(ALERTING_DIR / "policy.json"),
        "rules": load(ALERTING_DIR / "rules.json"),
        "slo": [load(path) for path in sorted(SLO_DIR.glob("*.json"))],
        "checks": load(SYNTHETIC_FILE) if SYNTHETIC_FILE.exists() else [],
    }
    receivers = {c["name"] for c in files["contact-points"]}
    timings = {t["name"] for t in files["mute-timings"]}
    for route in files["policy"]["routes"]:
        if route["receiver"] not in receivers:
            raise ApplyError(f"policy route to unknown contact point {route['receiver']}")
        for name in route.get("mute_time_intervals", []):
            if name not in timings:
                raise ApplyError(f"policy route uses unknown mute timing {name}")
    if files["rules"]["folderUid"] != FOLDER_UID:
        raise ApplyError("rules must live in the Perfect Day folder")
    if executions_per_month(files["checks"]) > FREE_EXECUTIONS:
        raise ApplyError("the checks would cost more than the free tier's synthetic executions")
    if browser_executions_per_month(files["checks"]) > FREE_BROWSER_EXECUTIONS:
        raise ApplyError("the browser checks would cost more than the free tier's browser runs")
    for slo in files["slo"]:
        for objective in slo["objectives"]:
            if not 0.9 <= objective["value"] <= 0.9999:
                raise ApplyError(f"SLO {slo['name']}: objective {objective['value']} looks wrong")
    for check in files["checks"]:
        check_body(check, SYNTHETIC_DIR)  # a missing script fails here, before any request
    return files


def apply(grafana: Grafana, files: dict[str, Any], steps: list[str]) -> None:
    secrets: dict[str, str] = {}
    if "dashboards" in steps:
        for name, dashboard in files["dashboards"].items():
            grafana.call(
                "POST",
                "/api/dashboards/db",
                {"dashboard": dashboard, "folderUid": FOLDER_UID, "overwrite": True},
            )
            print(f"  dashboard {dashboard['uid']} ({name})")
    if "mute-timings" in steps:
        for timing in files["mute-timings"]:
            name = urllib.parse.quote(timing["name"])
            if (
                grafana.call("GET", f"/api/v1/provisioning/mute-timings/{name}", ok_missing=True)
                is None
            ):
                grafana.call("POST", "/api/v1/provisioning/mute-timings", timing)
            else:
                grafana.call("PUT", f"/api/v1/provisioning/mute-timings/{name}", timing)
            print(f"  mute timing {timing['name']}")
    if "contact-points" in steps:
        secrets["ALERT_EMAIL"] = alert_email(grafana)
        secrets["IRM_INTEGRATION_URL"] = irm_integration_url(grafana)
        existing = {
            c.get("uid") for c in grafana.call("GET", "/api/v1/provisioning/contact-points")
        }
        for point in files["contact-points"]:
            body = fill(point, secrets)
            if point["uid"] in existing:
                grafana.call("PUT", f"/api/v1/provisioning/contact-points/{point['uid']}", body)
            else:
                grafana.call("POST", "/api/v1/provisioning/contact-points", body)
            print(f"  contact point {point['uid']} ({point['type']})")
    if "policy" in steps:
        current = grafana.call("GET", "/api/v1/provisioning/policies")
        grafana.call(
            "PUT",
            "/api/v1/provisioning/policies",
            merged_policy(current, files["policy"]["routes"]),
        )
        print(f"  policy: {len(files['policy']['routes'])} routes of ours")
    if "rules" in steps:
        group = files["rules"]
        title = urllib.parse.quote(group["title"])
        path = f"/api/v1/provisioning/folder/{group['folderUid']}/rule-groups/{title}"
        grafana.call("PUT", path, group)
        print(f"  rule group {group['title']}: {len(group['rules'])} rules")
    if "slo" in steps and files["slo"]:
        apply_slos(grafana, files["slo"])
    if "checks" in steps and files["checks"]:
        apply_checks(grafana, files["checks"])


def _runs(check: dict[str, Any]) -> int:
    """Runs a 30-day month: probes x (43,200 / minutes between runs)."""
    return len(check["probe_names"]) * 43_200 * 60_000 // check["frequency"]


def executions_per_month(checks: list[dict[str, Any]]) -> int:
    """Synthetic API test executions a month: every check but the browser ones."""
    return sum(_runs(c) for c in checks if "script_file" not in c)


def browser_executions_per_month(checks: list[dict[str, Any]]) -> int:
    """Browser check executions a month, a separate allowance (row 135)."""
    return sum(_runs(c) for c in checks if "script_file" in c)


def check_body(check: dict[str, Any], here: Path) -> dict[str, Any]:
    """The check as the Synthetic Monitoring API takes it, without our own keys. A check
    with a script_file is a k6 browser check: its script goes in base64."""
    body = {k: v for k, v in check.items() if k not in ("probe_names", "script_file")}
    if "script_file" in check:
        path = here / check["script_file"]
        if not path.is_file():
            raise ApplyError(f"check {check['job']}: no script {path.name}")
        body["settings"] = {"browser": {"script": base64.b64encode(path.read_bytes()).decode()}}
    return body


def put_secret(grafana: Grafana, name: str, value: str) -> None:
    """Create or replace a secure value only Synthetic Monitoring can decrypt. Never
    prints the value."""
    namespace = grafana.call("GET", "/api/frontend/settings")["namespace"]
    base = f"/apis/secret.grafana.app/v1beta1/namespaces/{namespace}/securevalues"
    body: dict[str, Any] = {
        "apiVersion": "secret.grafana.app/v1beta1",
        "kind": "SecureValue",
        "metadata": {"name": name},
        "spec": {
            "description": "The real-visitor check's test account password (row 135)",
            "value": value,
            "decrypters": ["synthetic-monitoring"],
        },
    }
    current = grafana.call("GET", f"{base}/{name}", ok_missing=True)
    # Fixed words only: CodeQL reads anything derived from the secret's name as the secret.
    if current is None:
        grafana.call("POST", base, body)
        print("  the check's password: stored in Grafana")
    else:
        body["metadata"]["resourceVersion"] = current["metadata"]["resourceVersion"]
        grafana.call("PUT", f"{base}/{name}", body)
        print("  the check's password: replaced in Grafana")


def apply_slos(grafana: Grafana, slos: list[dict[str, Any]]) -> None:
    """Add or update each SLO, matched by name. The stack assigns the uuid on the first add."""
    existing: dict[str, list[str]] = {}
    for current in grafana.call("GET", SLO_API).get("slos", []):
        existing.setdefault(current["name"], []).append(current["uuid"])
    for slo in slos:
        uuids = existing.get(slo["name"], [])
        if len(uuids) > 1:
            raise ApplyError(f"{len(uuids)} SLOs are named {slo['name']}: delete all but one")
        if uuids:
            uuid = uuids[0]
            grafana.call("PUT", f"{SLO_API}/{uuid}", {**slo, "uuid": uuid})
        else:
            uuid = (grafana.call("POST", SLO_API, slo) or {}).get("uuid")
            if not uuid:
                raise ApplyError(f"SLO {slo['name']}: the stack sent back no uuid")
        print(f"  slo {slo['name']}: {uuid}")


def apply_checks(grafana: Grafana, checks: list[dict[str, Any]]) -> None:
    """Add or update each check (matched by job) through the Synthetic Monitoring data source."""
    sources = grafana.call("GET", "/api/datasources")
    uids = [d["uid"] for d in sources if d["type"] == "synthetic-monitoring-datasource"]
    if len(uids) != 1:
        raise ApplyError("Synthetic Monitoring is not initialised on the stack")
    sm = f"/api/datasources/proxy/uid/{uids[0]}/sm"
    tenant = grafana.call("GET", f"{sm}/tenant")["id"]
    probes = {p["name"]: p["id"] for p in grafana.call("GET", f"{sm}/probe/list")}
    existing = {c["job"]: c for c in grafana.call("GET", f"{sm}/check/list")}
    for check in checks:
        body = check_body(check, SYNTHETIC_DIR)
        body["probes"] = [probes[name] for name in check["probe_names"]]
        body["tenantId"] = tenant
        if check["job"] in existing:
            body["id"] = existing[check["job"]]["id"]
            grafana.call("POST", f"{sm}/check/update", body)
        else:
            grafana.call("POST", f"{sm}/check/add", body)
        print(f"  check {check['job']}: {check['target']} from {', '.join(check['probe_names'])}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "what", nargs="*", help=" ".join(STEPS) + "; or deploy-marker or real-visitor-secret alone"
    )
    args = parser.parse_args(argv)
    if args.what == ["deploy-marker"]:
        return deploy_marker_main()
    if args.what == ["real-visitor-secret"]:
        return real_visitor_secret_main()
    unknown = [w for w in args.what if w not in STEPS]
    if unknown:
        parser.error(f"unknown: {' '.join(unknown)} (choose from {' '.join(STEPS)})")
    steps = [s for s in STEPS if s in args.what] if args.what else list(STEPS)
    try:
        files = plan()
        if args.dry_run:
            counts = {
                "dashboards": len(files["dashboards"]),
                "mute-timings": len(files["mute-timings"]),
                "contact-points": len(files["contact-points"]),
                "policy": len(files["policy"]["routes"]),
                "rules": len(files["rules"]["rules"]),
                "slo": len(files["slo"]),
                "checks": len(files["checks"]),
            }
            for step in steps:
                print(f"  {step}: {counts[step]}")
            print("dry run: every file checked, nothing sent")
            return 0
        url, token = (
            os.environ.get("GRAFANA_URL"),
            os.environ.get("GRAFANA_ADMIN_TOKEN"),
        )
        if not url or not token:
            raise ApplyError("set GRAFANA_URL and GRAFANA_ADMIN_TOKEN")
        apply(Grafana(url, token), files, steps)
    except ApplyError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        return 1
    print("applied")
    return 0


def real_visitor_secret_main() -> int:
    """`... | apply.py real-visitor-secret`: the test account's password, from a pipe only."""
    if sys.stdin.isatty():
        print(
            "apply: real-visitor-secret reads the password from a pipe "
            "(deploy/nuc-ops.md § Real-visitor check), never from a terminal",
            file=sys.stderr,
        )
        return 1
    password = sys.stdin.readline().rstrip("\n")
    url, token = os.environ.get("GRAFANA_URL"), os.environ.get("GRAFANA_ADMIN_TOKEN")
    try:
        if not password:
            raise ApplyError("no password on stdin")
        if not url or not token:
            raise ApplyError("set GRAFANA_URL and GRAFANA_ADMIN_TOKEN")
        put_secret(Grafana(url, token), REAL_VISITOR_SECRET, password)
    except ApplyError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        return 1
    return 0


def deploy_marker_main() -> int:
    """`apply.py deploy-marker | ssh nuc 'sudo install -m 600 /dev/stdin <file>'`."""
    if sys.stdout.isatty():
        print(
            "apply: deploy-marker writes a key; pipe it to the NUC's file "
            "(deploy/nuc-ops.md § B-Telemetry), never to a terminal",
            file=sys.stderr,
        )
        return 1
    url, token = os.environ.get("GRAFANA_URL"), os.environ.get("GRAFANA_ADMIN_TOKEN")
    try:
        if not url or not token:
            raise ApplyError("set GRAFANA_URL and GRAFANA_ADMIN_TOKEN")
        sys.stdout.write(deploy_marker_env(Grafana(url, token)))
    except ApplyError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        return 1
    print(f"deploy marks: key made for {MARKS_ACCOUNT}, older keys deleted", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
