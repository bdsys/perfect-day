"""Admin actions in the existing audit_log, named admin.<thing>.<verb> (tracker row 62).

meta holds tiers, counts and modes only: never an email address or a name.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    db: Session,
    admin_id: uuid.UUID,
    action: str,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    meta: dict | None = None,
) -> None:
    if not action.startswith("admin."):
        raise ValueError("admin audit actions start with 'admin.'")
    for value in (meta or {}).values():
        if isinstance(value, str) and "@" in value:
            raise ValueError("audit meta must not hold an email address")
    db.add(
        AuditLog(
            user_id=admin_id, action=action, target_type=target_type, target_id=target_id, meta=meta
        )
    )
    db.flush()


def recent(db: Session, limit: int = 20) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.action.like("admin.%"))
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
    )
