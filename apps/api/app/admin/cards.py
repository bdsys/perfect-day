"""The admin home page's health cards and their rules (tracker row 62).

Each card is ok, warning or problem, with the time its data is from. A source that can't
be read makes its card a problem that says so: never a blank card, never an error page.
Thresholds: docs/superpowers/specs/2026-12-05-admin-panel-design.md, "What it shows".
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, NamedTuple
from urllib.parse import urlencode

State = Literal["ok", "warning", "problem"]
_RANK = {"ok": 0, "warning": 1, "problem": 2}

NAS_STALE = timedelta(hours=36)
DELETIONS_STALE = timedelta(hours=26)  # copied before every nightly backup, at least
DRILL_STALE = timedelta(days=90)
OFFSITE_STALE = timedelta(days=90)
DISK_PROBLEM_PCT = 10.0
DISK_WARNING_PCT = 20.0
CERT_WARNING_DAYS = 60
CERT_PROBLEM_DAYS = 14
MODEL_CHECK_STALE = timedelta(days=8)
# The sent count moves even when nobody uses the site: the collector scrapes PostgreSQL,
# Redis, Garage, Caddy and the host every 60 s, and api, worker and beat export their
# metrics every 60 s. So a quiet quarter hour means nothing is getting through.
TELEMETRY_QUIET = timedelta(minutes=15)


@dataclass(frozen=True)
class Finding:
    """One reason a card is amber or red (row 117): what is wrong and what to do."""

    code: str
    state: State
    text: str
    link: str | None = None  # where to follow it up (row 127: the Logs page at the time)


@dataclass
class Card:
    title: str
    state: State
    as_of: datetime | None
    lines: list[tuple[str, str]] = field(default_factory=list)
    note: str | None = None
    findings: list[Finding] = field(default_factory=list)


def _card(
    title: str,
    as_of: datetime | None,
    lines: list[tuple[str, str]],
    findings: list[Finding],
    note: str | None = None,
) -> Card:
    """A card whose state is the worst of its findings."""
    state = _worst("ok", *(f.state for f in findings))
    return Card(title, state, as_of, lines, note, findings)


@dataclass(frozen=True)
class PlaceListInfo:
    """The offline town list (row 89): what is loaded and the last failed refresh."""

    row_count: int | None
    loaded_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    max_age_days: int


@dataclass(frozen=True)
class GarageInfo:
    healthy: bool
    objects: int
    bytes: int
    disk_free: int
    disk_total: int


@dataclass(frozen=True)
class ScanAiStats:
    failed_scans_24h: int
    partial_scans_24h: int
    dropped_google_7d: int
    ai_drafts_month: int
    ai_failed_month: int
    # Row 109: what the AI cost this month, and its calls with no known price.
    ai_cost_month: Decimal | None = None
    ai_unpriced_month: int = 0


@dataclass(frozen=True)
class PeopleStats:
    by_plan: dict[str, int]
    signups_7d: int
    signups_30d: int
    pending_deletion: int


class EmailRow(NamedTuple):
    """One of the newest emails on the card: kind, masked address, status, time, and for
    a failure or a skip its stored code (`last_error`: a code only, never body text or an
    address) and how many tries it had."""

    kind: str
    masked: str
    status: str
    when: datetime
    reason: str | None = None
    attempts: int = 0


@dataclass(frozen=True)
class EmailStats:
    """The outbox at a glance (row 127). Never a subject or a body. `waiting`: pending
    rows, the oldest queued at `oldest_waiting`. `due`: those whose time to go has come and that the
    dispatcher would pick (not round-ups held by the daily cap), the longest due since
    `oldest_due`; `next_try`: the soonest time one not yet due will go (a retry's
    backoff, or a Resend limit's hold). `recent` is the newest 10 (EmailRow)."""

    sent_today: int
    failed_24h: int
    recent: list[EmailRow]
    waiting: int = 0
    oldest_waiting: datetime | None = None
    due: int = 0
    oldest_due: datetime | None = None
    next_try: datetime | None = None
    last_failure: tuple[str, datetime] | None = None  # the newest failure in 24 h: code, when


@dataclass(frozen=True)
class TelemetryInfo:
    """The telemetry collector (row 81): answering, and what it has sent to Grafana Cloud.
    `sent_total` is spans plus metric points; `sent_changed_at` is when that total last
    changed (None: not known, Redis unreadable)."""

    ready: bool
    sent_total: int
    sent_changed_at: datetime | None


@dataclass(frozen=True)
class OverdueRow:
    kind: Literal["user", "diary"]
    id: uuid.UUID
    label: str
    due: datetime


class _Unreadable(Exception):  # noqa: N818
    pass


def _worst(*states: State) -> State:
    return max(states, key=lambda s: _RANK[s])


def _when(value: Any) -> datetime:
    """An ISO time from a status file; _Unreadable for anything else."""
    if not isinstance(value, str):
        raise _Unreadable
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise _Unreadable from e
    if parsed.tzinfo is None:
        raise _Unreadable
    return parsed


def _ago(when: datetime, now: datetime) -> str:
    delta = now - when
    if delta < timedelta(hours=1):
        return f"{max(int(delta.total_seconds() // 60), 0)} min ago"
    if delta < timedelta(days=2):
        return f"{int(delta.total_seconds() // 3600)} h ago"
    return f"{delta.days} days ago"


def _size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _unreadable(title: str, source: str, now: datetime) -> Card:
    text = f"Can't read {source}."
    return Card(
        title, "problem", now, [("Source", source)], text, [Finding("unreadable", "problem", text)]
    )


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def read_status_file(directory: Path, name: str) -> dict | None:
    """A status file as a dict; None when missing, unreadable, half-written or not an object."""
    try:
        data = json.loads((directory / name).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------


def _deletion_list(status: dict | None, held: int, now: datetime) -> tuple[str, list[Finding]]:
    """The list a restore repeats deletions from (row 67), copied by deletions-copy.sh."""
    found: list[Finding] = []
    if held:
        found.append(
            Finding(
                "deletions-held",
                "warning",
                f"{_plural(held, 'diary is', 'diaries are')} hidden since the last restore, "
                "waiting for the new owner to sign up again. See deploy/nuc-ops.md § B7.",
            )
        )
    try:
        if status is None:
            raise _Unreadable
        result, last = status.get("result"), status.get("last_copy")
        copied = _when(last) if last is not None else None
        records = int(status.get("records") or 0)
    except (_Unreadable, TypeError, ValueError):
        text = (
            "The list of deletions is not being copied to the NAS. "
            "Run scripts/nuc/30-backup.sh again: deploy/nuc-ops.md § B7."
        )
        return "never copied", [*found, Finding("deletions-never", "warning", text)]
    if copied is None or now - copied > DELETIONS_STALE:
        when = "never" if copied is None else f"{int((now - copied).total_seconds() // 3600)} h ago"
        why = f": {status['error']}" if status.get("error") else ""
        found.append(
            Finding(
                "deletions-stale",
                "problem",
                f"The list of deletions was last copied to the NAS {when} (over 26 h){why}. "
                "A restore now could bring deleted accounts back. See deploy/nuc-ops.md § B7.",
            )
        )
    elif result != "ok":
        found.append(
            Finding(
                "deletions-failed",
                "warning",
                f"The last copy of the list of deletions failed: {status.get('error') or result}. "
                "It is tried again every hour. See deploy/nuc-ops.md § B7.",
            )
        )
    ago = "never copied" if copied is None else f"copied {_ago(copied, now)}"
    return f"{_plural(records, 'record', 'records')}, {ago}", found


def backups_card(
    status: dict | None,
    drill: dict | None,
    offsite: dict | None,
    now: datetime,
    deletions: dict | None = None,
    held: int = 0,
) -> Card:
    title = "Backups"
    if status is None:
        return _unreadable(title, "backup-status.json", now)
    try:
        result = status.get("result")
        if not isinstance(result, str):
            raise _Unreadable
        nas = _when(status.get("last_nas_success"))
        attempt = _when(status.get("last_attempt"))
        local = status.get("last_local_success")
        local_at = _when(local) if local is not None else None
    except _Unreadable:
        return _unreadable(title, "backup-status.json", now)

    found: list[Finding] = []
    lines: list[tuple[str, str]] = [("Last night", result)]
    error = str(status["error"]) if status.get("error") else None
    if error:
        lines.append(("Error", error))
    why = f": {error}" if error else ""
    if result in ("failed", "nas_failed"):
        found.append(
            Finding(
                "backup-failed",
                "problem",
                f"Last night's backup failed{why}. See deploy/nuc-ops.md § B7.",
            )
        )
    elif result == "warning":
        found.append(
            Finding(
                "backup-warning",
                "warning",
                f"Last night's backup finished with a warning{why}. See deploy/nuc-ops.md § B7.",
            )
        )
    dumps = status.get("dumps")
    if isinstance(dumps, dict) and dumps.get("error"):
        found.append(
            Finding(
                "old-dumps",
                "warning",
                f"Clearing old database dumps failed: {dumps['error']}. "
                "The backups themselves aren't affected. See deploy/nuc-ops.md § B7.",
            )
        )
    lines.append(("Last NAS copy", _ago(nas, now)))
    if now - nas > NAS_STALE:
        hours = int((now - nas).total_seconds() // 3600)
        found.append(
            Finding(
                "nas-stale",
                "problem",
                f"No NAS copy for {hours} h (over 36). "
                "Check last night's backup: deploy/nuc-ops.md § B7.",
            )
        )
    if local_at is not None:
        lines.append(("Last local copy", _ago(local_at, now)))
    sizes = status.get("sizes")
    if isinstance(sizes, dict) and sizes:
        total = sum(v for v in sizes.values() if isinstance(v, int))
        lines.append(("Size", _size(total)))
    nights = status.get("nas_nights")
    lines.append(("Nights on the NAS", str(nights) if isinstance(nights, int) else "not known yet"))
    deletion_line, deletion_findings = _deletion_list(deletions, held, now)
    lines.append(("Deletion list", deletion_line))
    found += deletion_findings

    if drill is None:
        lines.append(("Last restore drill", "never"))
        found.append(
            Finding(
                "drill-never",
                "warning",
                "No restore drill has ever been run. Run one: deploy/nuc-ops.md § B7.",
            )
        )
    else:
        try:
            drilled = _when(drill.get("finished_at"))
        except _Unreadable:
            return _unreadable(title, "drill-status.json", now)
        drill_result = drill.get("result")
        lines.append(("Last restore drill", f"{drill_result}, {_ago(drilled, now)}"))
        if drill_result != "passed":
            found.append(
                Finding(
                    "drill-failed",
                    "problem",
                    "The last restore drill failed. See deploy/nuc-ops.md § B7.",
                )
            )
        elif now - drilled > DRILL_STALE:
            found.append(
                Finding(
                    "drill-stale",
                    "warning",
                    f"The last restore drill is {(now - drilled).days} days old (over 90). "
                    "Run one: deploy/nuc-ops.md § B7.",
                )
            )

    offsite_date = None
    if offsite is not None:
        try:
            offsite_date = date.fromisoformat(str(offsite.get("date")))
        except ValueError:
            offsite_date = None
    if offsite_date is None:
        lines.append(("Offsite copy", "never recorded"))
        found.append(
            Finding(
                "offsite-never",
                "warning",
                "No offsite copy recorded. Take one, then press Offsite copy taken.",
            )
        )
    else:
        days = (now.date() - offsite_date).days
        lines.append(("Offsite copy", f"{days} days ago"))
        if timedelta(days=days) > OFFSITE_STALE:
            found.append(
                Finding(
                    "offsite-stale",
                    "warning",
                    f"The offsite copy is {days} days old (over 90). "
                    "Take a new one, then press Offsite copy taken.",
                )
            )
    return _card(title, attempt, lines, found)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def storage_card(garage: GarageInfo | None, now: datetime) -> Card:
    title = "Storage"
    if garage is None or garage.disk_total <= 0:
        return _unreadable(title, "Garage's admin API", now)
    free_pct = garage.disk_free * 100 / garage.disk_total
    found: list[Finding] = []
    if not garage.healthy:
        found.append(
            Finding(
                "garage",
                "problem",
                "Garage, the photo store, reports it isn't healthy. "
                "See deploy/nuc-ops.md § B-Storage.",
            )
        )
    if free_pct < DISK_PROBLEM_PCT:
        found.append(
            Finding(
                "disk",
                "problem",
                f"Free disk is {free_pct:.0f}% (under 10%). Free space on the NUC.",
            )
        )
    elif free_pct < DISK_WARNING_PCT:
        found.append(
            Finding(
                "disk",
                "warning",
                f"Free disk is {free_pct:.0f}% (under 20%). Free space on the NUC soon.",
            )
        )
    lines = [
        ("Garage", "healthy" if garage.healthy else "not healthy"),
        ("Photo objects", f"{garage.objects:,}"),
        ("Photo store size", _size(garage.bytes)),
        ("Free disk", f"{free_pct:.0f}% ({_size(garage.disk_free)} of {_size(garage.disk_total)})"),
    ]
    return _card(title, now, lines, found)


# ---------------------------------------------------------------------------
# Site
# ---------------------------------------------------------------------------


def site_card(
    deploy: dict | None,
    probes: dict[str, bool] | None,
    cert_not_after: date | None,
    now: datetime,
    *,
    places: PlaceListInfo | None = None,
) -> Card:
    title = "Site"
    found: list[Finding] = []
    lines: list[tuple[str, str]] = []
    unreadable_deploy = Finding("deploy", "problem", "Can't read deploy-status.json.")

    if deploy is None:
        found.append(unreadable_deploy)
    else:
        try:
            finished = _when(deploy.get("finished_at"))
            commit = str(deploy.get("commit") or "")[:7] or "unknown"
            result = str(deploy.get("result"))
            lines.append(("Deployed", f"{commit}, {_ago(finished, now)} ({result})"))
            if result != "ok":
                found.append(
                    Finding(
                        "deploy",
                        "problem",
                        f"The last deploy ({commit}) {result}. "
                        "See deploy/nuc-ops.md § B-Update and § B-Rollback.",
                    )
                )
        except _Unreadable:
            found.append(unreadable_deploy)

    names = {"api": "API", "web": "Web", "worker": "Worker", "beat": "Beat"}
    if probes is None:
        found.append(Finding("services", "problem", "Can't check the services."))
    else:
        for key, label in names.items():
            up = probes.get(key, False)
            lines.append((label, "up" if up else "down"))
            if not up:
                found.append(
                    Finding(
                        key,
                        "problem",
                        f"{label} is down. Check: docker compose --profile nuc ps {key}.",
                    )
                )

    renew = "Renew it: deploy/cloudflare.md § Section 4."
    if cert_not_after is None:
        found.append(
            Finding(
                "cert",
                "problem",
                "ORIGIN_CERT_NOT_AFTER is not set. See deploy/cloudflare.md § Section 4.",
            )
        )
    else:
        days = (cert_not_after - now.date()).days
        lines.append(("Origin certificate", f"{days} days left ({cert_not_after.isoformat()})"))
        if days < CERT_WARNING_DAYS:
            state: State = "problem" if days < CERT_PROBLEM_DAYS else "warning"
            found.append(
                Finding("cert", state, f"The origin certificate expires in {days} days. {renew}")
            )

    if places is not None:
        state, line, note = _town_list(places, now)
        lines.append(("Town list", line))
        if note:
            found.append(Finding("town-list", state, f"Town list: {note}"))
    texts = [f.text for f in found if f.code in ("deploy", "services", "town-list")]
    return _card(title, now, lines, found, " ".join(texts) or None)


def _town_list(p: PlaceListInfo, now: datetime) -> tuple[State, str, str | None]:
    """Row 89: warns when the list never loaded, or is past twice its refresh age."""
    if p.loaded_at is None or not p.row_count:
        why = f" Last try: {p.last_error}" if p.last_error else ""
        return "warning", "not loaded yet", f"Photo places stay unnamed until it loads.{why}"
    line = f"{p.row_count:,} towns, loaded {_ago(p.loaded_at, now)}"
    if p.max_age_days <= 0:
        return "ok", f"{line} (refreshing off)", None
    if now - p.loaded_at > timedelta(days=2 * p.max_age_days):
        why = f": {p.last_error}" if p.last_error else ""
        return "warning", line, f"The town list has not refreshed{why}"
    return "ok", line, None


# ---------------------------------------------------------------------------
# Scans and AI: only ever warns
# ---------------------------------------------------------------------------


def scans_ai_card(stats: ScanAiStats | None, model_check: dict | None, now: datetime) -> Card:
    title = "Scans and AI"
    if stats is None:
        return _unreadable(title, "the database", now)
    found: list[Finding] = []
    lines = [
        ("Failed scans, last 24 h", str(stats.failed_scans_24h)),
        ("Partial scans, last 24 h", str(stats.partial_scans_24h)),
        ("Google connections dropped, last 7 days", str(stats.dropped_google_7d)),
        ("AI drafts this month", f"{stats.ai_drafts_month} made, {stats.ai_failed_month} failed"),
    ]
    if stats.ai_cost_month is not None:
        cost = f"${stats.ai_cost_month:.2f}"
        if stats.ai_unpriced_month:
            cost += f", plus {stats.ai_unpriced_month} calls with no known price"
            found.append(
                Finding(
                    "unpriced",
                    "warning",
                    _plural(stats.ai_unpriced_month, "AI call", "AI calls")
                    + " this month "
                    + ("has" if stats.ai_unpriced_month == 1 else "have")
                    + " no known price: add the model to app/services/ai_costs.py.",
                )
            )
        lines.append(("AI cost this month", cost))
    if stats.failed_scans_24h or stats.partial_scans_24h:
        parts = []
        if stats.failed_scans_24h:
            parts.append(_plural(stats.failed_scans_24h, "scan failed", "scans failed"))
        if stats.partial_scans_24h:
            verb = "was" if stats.partial_scans_24h == 1 else "were"
            parts.append(f"{stats.partial_scans_24h} {verb} partial")
        found.append(
            Finding(
                "scans",
                "warning",
                f"{' and '.join(parts)} in the last 24 h. See the Logs page (worker).",
            )
        )
    if stats.dropped_google_7d:
        found.append(
            Finding(
                "google",
                "warning",
                f"{_plural(stats.dropped_google_7d, 'Google connection', 'Google connections')}"
                " dropped in the last 7 days. The family reconnects in Settings.",
            )
        )
    if stats.ai_failed_month:
        found.append(
            Finding(
                "ai-failed",
                "warning",
                f"{_plural(stats.ai_failed_month, 'AI draft', 'AI drafts')} failed this month."
                " See the Logs page (worker).",
            )
        )

    if model_check is None:
        lines.append(("Model check", "not run yet"))
        found.append(
            Finding(
                "model-check",
                "warning",
                "The weekly model check hasn't run yet. It runs Mondays at 06:00 UTC.",
            )
        )
    else:
        try:
            checked = _when(model_check.get("checked_at"))
        except _Unreadable:
            checked = None
        warnings = model_check.get("warnings") or []
        if checked is None:
            lines.append(("Model check", "unreadable"))
            found.append(
                Finding("model-check", "warning", "The weekly model check's result is unreadable.")
            )
        else:
            if model_check.get("skipped"):
                text = "skipped (no API key)"
            elif warnings:
                text = "; ".join(
                    f"{w.get('code')}: {w.get('model')}" for w in warnings if isinstance(w, dict)
                )
            else:
                text = "current"
            lines.append(("Model check", f"{text}, {_ago(checked, now)}"))
            if warnings:
                found.append(
                    Finding(
                        "model-check",
                        "warning",
                        f"The model check warns: {text}. See design/04-llm-integration.md.",
                    )
                )
            elif now - checked > MODEL_CHECK_STALE:
                found.append(
                    Finding(
                        "model-check",
                        "warning",
                        f"The weekly model check is {(now - checked).days} days old."
                        " Check that beat is running.",
                    )
                )
    return _card(title, now, lines, found)


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


def people_card(stats: PeopleStats | None, overdue: list[OverdueRow] | None, now: datetime) -> Card:
    title = "People"
    if stats is None or overdue is None:
        return _unreadable(title, "the database", now)
    plans = ", ".join(f"{plan} {n}" for plan, n in sorted(stats.by_plan.items())) or "none"
    lines = [
        ("Accounts by plan", plans),
        ("New sign-ups", f"{stats.signups_7d} in 7 days, {stats.signups_30d} in 30 days"),
        ("Waiting to be deleted", str(stats.pending_deletion)),
        ("Overdue deletes", str(len(overdue))),
    ]
    for row in overdue:
        lines.append((f"Overdue {row.kind}", f"{row.label}, due {_ago(row.due, now)}"))
    found = []
    if overdue:
        found.append(
            Finding(
                "overdue",
                "problem",
                f"{_plural(len(overdue), 'delete is', 'deletes are')} over 2 h overdue: the hourly"
                " delete job isn't keeping up. Check worker and beat on the Logs page.",
            )
        )
    return _card(title, now, lines, found)


EMAIL_PLAN_DAILY_LIMIT = 100  # Resend's free plan
EMAIL_DAILY_CAP = 90  # app.core.config email_daily_cap's default: round-ups wait from here
# dispatch_email runs every minute: mail due for longer and still not sent means a stopped
# worker or beat, or no Resend key. Mail waiting for a retry or a Resend limit isn't due.
EMAIL_WAIT_LIMIT = timedelta(minutes=10)


def email_card(
    stats: EmailStats | None, now: datetime, cap: int = EMAIL_DAILY_CAP
) -> Card:
    """Sends, failures, mail waiting and the daily cap (row 127)."""
    title = "Email"
    if stats is None:
        return _unreadable(title, "the database", now)
    waiting = "None"
    if stats.waiting and stats.oldest_waiting is not None:
        waiting = f"{stats.waiting}, oldest queued {_ago(stats.oldest_waiting, now)}"
        if not stats.due and stats.next_try is not None:
            waiting += f", next try {stats.next_try.astimezone(UTC):%H:%M} UTC"
    lines = [
        ("Sent today", f"Sent today: {stats.sent_today} of {EMAIL_PLAN_DAILY_LIMIT}"),
        ("Failed, last 24 h", str(stats.failed_24h)),
        ("Waiting", waiting),
    ]
    for row in stats.recent:
        lines.append((f"{row.kind} to {row.masked}", _email_row_text(row, now)))
    found = []
    if stats.failed_24h:
        failed = f"{_plural(stats.failed_24h, 'email', 'emails')} failed in the last 24 hours"
        if stats.last_failure is None:
            found.append(Finding("email-failed", "warning", f"{failed}; see the Email card"))
        else:
            code, when = stats.last_failure
            found.append(
                Finding(
                    "email-failed",
                    "warning",
                    f"{failed}; the latest, at {when.astimezone(UTC):%H:%M} UTC:"
                    f" {email_reason(code)}",
                    link=_worker_log_link(when),
                )
            )
    if stats.due and stats.oldest_due is not None and now - stats.oldest_due > EMAIL_WAIT_LIMIT:
        found.append(
            Finding(
                "email-waiting",
                "warning",
                f"{_plural(stats.due, 'email', 'emails')} due and not sent, the oldest for"
                f" {_ago(stats.oldest_due, now).removesuffix(' ago')}: check worker and beat"
                " on the Logs page, and that RESEND_API_KEY is set",
            )
        )
    if stats.sent_today >= cap:
        found.append(
            Finding("email-cap", "warning", "Round-ups are waiting until tomorrow")
        )
    return _card(title, now, lines, found)


def email_reason(code: str) -> str:
    """A stored email code (`last_error`) in plain words, with what to do."""
    if code == "reserved_domain":
        return "a test address, never sent"
    if code == "network":
        return "Resend couldn't be reached (network or DNS)"
    if code == "200:no_id":
        return "Resend answered without an id, so it may have gone: check Resend's email log"
    if code.startswith("error:"):
        return f"an error in the app ({code[6:]}): see the worker's log at that time"
    status = code.split(":", 1)[0]
    if status in ("401", "403"):
        return (
            "Resend refused the key or the sender: check RESEND_API_KEY, and that the"
            " domain is still verified at Resend"
        )
    if status in ("400", "404", "405", "409", "422"):
        return (
            "Resend refused this email (an address or a field it won't take); another try"
            " won't help"
        )
    if status == "429":
        return "Resend's limit, and it ran out of tries"
    if status.isdigit() and len(status) == 3 and status.startswith("5"):
        return "Resend had a problem on its side"
    return f"Resend said {code}"


def _email_row_text(row: EmailRow, now: datetime) -> str:
    text = f"{row.status}, {_ago(row.when, now)}"
    if row.status == "failed" and row.reason:
        tries = _plural(row.attempts, "try", "tries")
        return f"{text}, after {tries}: {email_reason(row.reason)} ({row.reason})"
    if row.status == "skipped" and row.reason:
        return f"{text}: {email_reason(row.reason)}"
    return text


def _worker_log_link(when: datetime) -> str:
    """The Logs page: the worker's warnings and errors up to 2 minutes after `when`."""
    pairs = [("service", "worker")]
    pairs += [("severity", s) for s in ("critical", "error", "warning")]
    before = (when + timedelta(minutes=2)).astimezone(UTC).isoformat()
    pairs += [("since", "all"), ("before", before)]
    return "/logs?" + urlencode(pairs)


GATEWAY_CHECK_FRESH = timedelta(minutes=30)  # app.services.llm_gateway.CHECK_FRESH


def llm_gateway_card(
    set_up: bool,
    switch: dict | None,
    check: dict | None,
    drafts_day: int | None,
    now: datetime,
) -> Card:
    """The local AI gateway (row 28): set up or not, the switch, and the last check."""
    title = "Local AI (gateway)"
    if not set_up:
        return Card(title, "ok", now, [("Status", "Not set up")])
    if not switch or switch.get("enabled") is not True:
        lines = [("Status", "Off: drafts go to Claude")]
        if switch and switch.get("auto_off") == "not_laptop":
            try:
                when = f"{_ago(_when(switch.get('at')), now)}: "
            except _Unreadable:
                when = ""
            lines.append(
                (
                    "Turned off by itself",
                    f"{when}a reply came from a model that is not on the laptop",
                )
            )
            text = (
                "Local AI turned itself off: a reply came from a model that is not on the"
                " laptop. Drafts go to Claude. See design/04-llm-integration.md § Local AI gateway."
            )
            return _card(title, now, lines, [Finding("auto-off", "warning", text)])
        return Card(title, "ok", now, lines)

    check = check or {}
    try:
        checked_at: datetime | None = _when(check.get("checked_at"))
    except _Unreadable:
        checked_at = None
    if checked_at is not None and check.get("ok") is True:
        if now - checked_at < GATEWAY_CHECK_FRESH:
            return Card(
                title,
                "ok",
                checked_at,
                [
                    ("Status", "On"),
                    ("Last check", f"{_ago(checked_at, now)}, laptop only"),
                    (
                        "Drafts by the laptop, last 24 h",
                        "?" if drafts_day is None else str(drafts_day),
                    ),
                ],
            )
        shown = f"{_ago(checked_at, now)}, too old"
    elif checked_at is not None:
        shown = str(check.get("reason") or "failed")
    else:
        shown = "none yet"
    return _card(
        title,
        checked_at,
        [("Status", "On, but not in use: drafts go to Claude"), ("Last check", shown)],
        [
            Finding(
                "not-in-use",
                "warning",
                f"Local AI is on but not in use (last check: {shown}); drafts go to Claude.",
            )
        ],
    )


def telemetry_card(info: TelemetryInfo | None, now: datetime) -> Card:
    """Performance data (row 81): is the collector up, and is data reaching Grafana."""
    title = "Performance data"
    if info is None or not info.ready:
        return _card(
            title,
            now,
            [("Collector", "not answering")],
            [
                Finding(
                    "down",
                    "problem",
                    "The telemetry container isn't answering."
                    " Check it: deploy/nuc-ops.md § B-Telemetry.",
                )
            ],
        )
    changed = info.sent_changed_at
    lines = [
        ("Collector", "running"),
        ("Spans and points sent", f"{info.sent_total:,}"),
        ("Last change in sent data", "unknown" if changed is None else _ago(changed, now)),
    ]
    found: list[Finding] = []
    if changed is not None and now - changed >= TELEMETRY_QUIET:
        from app.admin.health_watch import since_text  # it imports this module

        found.append(
            Finding(
                "not-sending",
                "problem",
                f"Not reaching Grafana {since_text(changed, now)}."
                " Check the key and the container: deploy/nuc-ops.md § B-Telemetry.",
            )
        )
    return _card(title, now, lines, found)
