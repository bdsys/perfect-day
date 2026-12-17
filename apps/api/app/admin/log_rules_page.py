"""The admin panel's Log rules page (tracker row 117).

Andrew adds, edits and deletes the rules here; app/services/log_rules.py says what they
do. A new or changed rule is shown with what it matches in the last 24 hours before it is
saved. Every change is audited (without the rule's text) and rewrites the collector's
file; a saved "Don't keep" rule also queues the deletion of the lines already stored.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.admin import audit
from app.admin.config import get_admin_settings
from app.admin.db import get_sync_session
from app.admin.guards import Admin, check_csrf, page, redirect, require_admin
from app.admin.logs import LogLine, logs_engine
from app.models import LogRule
from app.services.log_rules import (
    ACTIONS,
    SERVICES,
    SEVERITIES,
    Rule,
    match_sql,
    validate_rule,
    write_rules_file,
)

log = structlog.get_logger()
router = APIRouter()

PREVIEW_PERIOD = timedelta(hours=24)
PREVIEW_LINES = 5


@dataclass(frozen=True)
class Preview:
    count: int | None  # None when the logs can't be read
    lines: list[LogLine]


def sync_rules_file(db: Session) -> None:
    """Rewrite the collector's file from the database, where one is configured. A failure
    is logged, never raised: the watcher rewrites it every minute."""
    path = get_admin_settings().log_rules_file
    if not path:
        return
    try:
        write_rules_file(path, [r.as_rule() for r in db.scalars(select(LogRule))])
    except OSError:
        log.exception("log_rules_file_write_failed", path=path)


def queue_delete_dropped() -> None:
    """Ask the worker to delete stored lines the drop rules match, over all the kept days.
    Best effort: beat's 15-minute run covers the last hour."""
    try:
        from app.workers.celery_app import celery_app

        celery_app.send_task(
            "app.workers.log_rules.delete_dropped", kwargs={"all_time": True}, retry=False
        )
    except Exception:
        log.warning("delete_dropped_not_queued")


def _since(now: datetime) -> datetime:
    return (now - PREVIEW_PERIOD).astimezone(UTC).replace(tzinfo=None)


def _count(rule: Rule, now: datetime) -> int | None:
    engine = logs_engine()
    if engine is None:
        return None
    cond, params = match_sql([rule])
    try:
        with engine.connect() as conn:
            return int(
                conn.execute(
                    text(f"SELECT count(*) FROM log_lines WHERE time >= :after AND {cond}"),  # noqa: S608
                    {**params, "after": _since(now)},
                ).scalar_one()
            )
    except SQLAlchemyError:
        return None


def _preview(rule: Rule, now: datetime) -> Preview:
    engine = logs_engine()
    if engine is None:
        return Preview(None, [])
    cond, params = match_sql([rule])
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT time, data->>'service', data->>'severity', data->>'message' "  # noqa: S608
                    f"FROM log_lines WHERE time >= :after AND {cond} "
                    "ORDER BY time DESC LIMIT :limit"
                ),
                {**params, "after": _since(now), "limit": PREVIEW_LINES},
            ).all()
    except SQLAlchemyError:
        return Preview(None, [])
    lines = [
        LogLine(t.replace(tzinfo=UTC), svc or "?", sev or "info", msg or "")
        for t, svc, sev, msg in rows
    ]
    return Preview(_count(rule, now), lines)


def _form_ctx(**kw: object) -> dict:
    ctx: dict = {
        "actions": ACTIONS,
        "services": SERVICES,
        "severities": SEVERITIES,
        "errors": [],
        "preview": None,
        "rule_id": "",
        "action": "drop",
        "contains": "",
        "service": "",
        "chosen": [],
        "note": "",
    }
    ctx.update(kw)
    return ctx


@router.get("/log-rules")
def rules_page(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    now = datetime.now(UTC)
    rules = list(db.scalars(select(LogRule).order_by(LogRule.action, LogRule.created_at)))
    rows = [(r, _count(r.as_rule(), now)) for r in rules]
    ctx = {"rows": rows, "actions": ACTIONS, "collected": logs_engine() is not None}
    return page(request, "log_rules.html", ctx, admin)


@router.get("/log-rules/new")
def new_rule(
    request: Request, service: str = "", contains: str = "", admin: Admin = Depends(require_admin)
) -> Response:
    service = service if service in SERVICES else ""
    return page(
        request, "log_rule_form.html", _form_ctx(service=service, contains=contains[:200]), admin
    )


@router.get("/log-rules/{rule_id}/edit")
def edit_rule(
    request: Request,
    rule_id: uuid.UUID,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    rule = db.get(LogRule, rule_id)
    if rule is None:
        return redirect("/log-rules")
    ctx = _form_ctx(
        rule_id=str(rule.id),
        action=rule.action,
        contains=rule.contains,
        service=rule.service,
        chosen=list(rule.severities),
        note=rule.note,
    )
    return page(request, "log_rule_form.html", ctx, admin)


def _submitted(
    action: str, contains: str, service: str, severity: list[str], note: str, rule_id: str
) -> dict:
    return {
        "action": action,
        "contains": contains,
        "service": service,
        "chosen": [s for s in SEVERITIES if s in severity],
        "note": note.strip()[:300],
        "rule_id": rule_id,
    }


@router.post("/log-rules/preview")
def preview_rule(
    request: Request,
    csrf: str = Form(""),
    action: str = Form("drop"),
    contains: str = Form(""),
    service: str = Form(""),
    severity: list[str] = Form([]),  # noqa: B008 - FastAPI form parameter
    note: str = Form(""),
    rule_id: str = Form(""),
    admin: Admin = Depends(require_admin),
) -> Response:
    check_csrf(csrf, admin.session)
    values = _submitted(action, contains, service, severity, note, rule_id)
    errors = validate_rule(action, contains, service, severity)
    if errors:
        return page(request, "log_rule_form.html", _form_ctx(**values, errors=errors), admin)
    rule = Rule(action, contains, service, tuple(values["chosen"]))
    ctx = _form_ctx(**values, preview=_preview(rule, datetime.now(UTC)))
    return page(request, "log_rule_form.html", ctx, admin)


@router.post("/log-rules/save")
def save_rule(
    request: Request,
    csrf: str = Form(""),
    action: str = Form("drop"),
    contains: str = Form(""),
    service: str = Form(""),
    severity: list[str] = Form([]),  # noqa: B008 - FastAPI form parameter
    note: str = Form(""),
    rule_id: str = Form(""),
    previewed: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    values = _submitted(action, contains, service, severity, note, rule_id)
    errors = validate_rule(action, contains, service, severity)
    if errors:
        return page(request, "log_rule_form.html", _form_ctx(**values, errors=errors), admin)
    if previewed != "1":
        rule = Rule(action, contains, service, tuple(values["chosen"]))
        ctx = _form_ctx(**values, preview=_preview(rule, datetime.now(UTC)))
        return page(request, "log_rule_form.html", ctx, admin)

    existing = None
    if rule_id:
        try:
            existing = db.get(LogRule, uuid.UUID(rule_id))
        except ValueError:
            existing = None
        if existing is None:
            return redirect("/log-rules")
    row = existing or LogRule(created_by=admin.user.id)
    row.action = action
    row.contains = contains
    row.service = service
    row.severities = values["chosen"]
    row.note = values["note"]
    if existing is None:
        db.add(row)
    db.flush()
    verb = "update" if existing is not None else "create"
    audit.record(
        db, admin.user.id, f"admin.log_rule.{verb}", "log_rule", row.id, {"action": action}
    )
    db.commit()
    sync_rules_file(db)
    if action == "drop":
        queue_delete_dropped()
    return redirect("/log-rules")


@router.post("/log-rules/{rule_id}/delete")
def delete_rule(
    rule_id: uuid.UUID,
    csrf: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    rule = db.get(LogRule, rule_id)
    if rule is not None:
        action = rule.action
        db.delete(rule)
        audit.record(
            db, admin.user.id, "admin.log_rule.delete", "log_rule", rule_id, {"action": action}
        )
        db.commit()
        sync_rules_file(db)
    return redirect("/log-rules")
