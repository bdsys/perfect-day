"""The admin home page's health cards and their rules (tracker row 62).

Each card is ok, warning or problem, with the time its data is from. A source that can't
be read makes its card a problem that says so: never a blank card, never an error page.
Thresholds: docs/superpowers/specs/2026-12-05-admin-panel-design.md, "What it shows".
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

State = Literal["ok", "warning", "problem"]
_RANK = {"ok": 0, "warning": 1, "problem": 2}

NAS_STALE = timedelta(hours=36)
DRILL_STALE = timedelta(days=90)
OFFSITE_STALE = timedelta(days=90)
DISK_PROBLEM_PCT = 10.0
DISK_WARNING_PCT = 20.0
CERT_WARNING_DAYS = 60
CERT_PROBLEM_DAYS = 14
MODEL_CHECK_STALE = timedelta(days=8)


@dataclass
class Card:
    title: str
    state: State
    as_of: datetime | None
    lines: list[tuple[str, str]] = field(default_factory=list)
    note: str | None = None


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
    return Card(title, "problem", now, [("Source", source)], note=f"Can't read {source}.")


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


def backups_card(
    status: dict | None, drill: dict | None, offsite: dict | None, now: datetime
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

    states: list[State] = ["ok"]
    lines: list[tuple[str, str]] = [("Last night", result)]
    if status.get("error"):
        lines.append(("Error", str(status["error"])))
    if result in ("failed", "nas_failed"):
        states.append("problem")
    elif result == "warning":
        states.append("warning")
    lines.append(("Last NAS copy", _ago(nas, now)))
    if now - nas > NAS_STALE:
        states.append("problem")
    if local_at is not None:
        lines.append(("Last local copy", _ago(local_at, now)))
    sizes = status.get("sizes")
    if isinstance(sizes, dict) and sizes:
        total = sum(v for v in sizes.values() if isinstance(v, int))
        lines.append(("Size", _size(total)))
    nights = status.get("nas_nights")
    lines.append(("Nights on the NAS", str(nights) if isinstance(nights, int) else "not known yet"))

    note = None
    if drill is None:
        lines.append(("Last restore drill", "never"))
        states.append("warning")
    else:
        try:
            drilled = _when(drill.get("finished_at"))
        except _Unreadable:
            return _unreadable(title, "drill-status.json", now)
        drill_result = drill.get("result")
        lines.append(("Last restore drill", f"{drill_result}, {_ago(drilled, now)}"))
        if drill_result != "passed":
            states.append("problem")
        elif now - drilled > DRILL_STALE:
            states.append("warning")

    offsite_date = None
    if offsite is not None:
        try:
            offsite_date = date.fromisoformat(str(offsite.get("date")))
        except ValueError:
            offsite_date = None
    if offsite_date is None:
        lines.append(("Offsite copy", "never recorded"))
        states.append("warning")
    else:
        days = (now.date() - offsite_date).days
        lines.append(("Offsite copy", f"{days} days ago"))
        if timedelta(days=days) > OFFSITE_STALE:
            states.append("warning")
    return Card(title, _worst(*states), attempt, lines, note)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def storage_card(garage: GarageInfo | None, now: datetime) -> Card:
    title = "Storage"
    if garage is None or garage.disk_total <= 0:
        return _unreadable(title, "Garage's admin API", now)
    free_pct = garage.disk_free * 100 / garage.disk_total
    states: list[State] = ["ok"]
    if not garage.healthy:
        states.append("problem")
    if free_pct < DISK_PROBLEM_PCT:
        states.append("problem")
    elif free_pct < DISK_WARNING_PCT:
        states.append("warning")
    lines = [
        ("Garage", "healthy" if garage.healthy else "not healthy"),
        ("Photo objects", f"{garage.objects:,}"),
        ("Photo store size", _size(garage.bytes)),
        ("Free disk", f"{free_pct:.0f}% ({_size(garage.disk_free)} of {_size(garage.disk_total)})"),
    ]
    return Card(title, _worst(*states), now, lines)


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
    states: list[State] = ["ok"]
    lines: list[tuple[str, str]] = []
    notes: list[str] = []

    if deploy is None:
        states.append("problem")
        notes.append("Can't read deploy-status.json.")
    else:
        try:
            finished = _when(deploy.get("finished_at"))
            commit = str(deploy.get("commit") or "")[:7] or "unknown"
            result = str(deploy.get("result"))
            lines.append(("Deployed", f"{commit}, {_ago(finished, now)} ({result})"))
            if result != "ok":
                states.append("problem")
        except _Unreadable:
            states.append("problem")
            notes.append("Can't read deploy-status.json.")

    names = {"api": "API", "web": "Web", "worker": "Worker", "beat": "Beat"}
    if probes is None:
        states.append("problem")
        notes.append("Can't check the services.")
    else:
        for key, label in names.items():
            up = probes.get(key, False)
            lines.append((label, "up" if up else "down"))
            if not up:
                states.append("problem")

    if cert_not_after is None:
        states.append("problem")
        notes.append("ORIGIN_CERT_NOT_AFTER is not set.")
    else:
        days = (cert_not_after - now.date()).days
        lines.append(("Origin certificate", f"{days} days left ({cert_not_after.isoformat()})"))
        if days < CERT_PROBLEM_DAYS:
            states.append("problem")
        elif days < CERT_WARNING_DAYS:
            states.append("warning")

    if places is not None:
        state, line, note = _town_list(places, now)
        states.append(state)
        lines.append(("Town list", line))
        if note:
            notes.append(note)
    return Card(title, _worst(*states), now, lines, " ".join(notes) or None)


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
    states: list[State] = ["ok"]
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
            states.append("warning")
        lines.append(("AI cost this month", cost))
    if stats.failed_scans_24h or stats.partial_scans_24h or stats.dropped_google_7d:
        states.append("warning")
    if stats.ai_failed_month:
        states.append("warning")

    if model_check is None:
        lines.append(("Model check", "not run yet"))
        states.append("warning")
    else:
        try:
            checked = _when(model_check.get("checked_at"))
        except _Unreadable:
            checked = None
        warnings = model_check.get("warnings") or []
        if checked is None:
            lines.append(("Model check", "unreadable"))
            states.append("warning")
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
            if warnings or now - checked > MODEL_CHECK_STALE:
                states.append("warning")
    return Card(title, _worst(*states), now, lines)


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
    return Card(title, "problem" if overdue else "ok", now, lines)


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
            return Card(title, "warning", now, lines)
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
    return Card(
        title,
        "warning",
        checked_at,
        [("Status", "On, but not in use: drafts go to Claude"), ("Last check", shown)],
    )
