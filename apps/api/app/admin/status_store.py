"""admin_status rows: small values the admin panel shows (tracker row 62)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models import AdminStatus

OFFSITE = "offsite_copy"  # {"date": "YYYY-MM-DD"}
MODEL_CHECK = "model_check"  # {"checked_at", "configured", "warnings", "skipped"}
LLM_GATEWAY = "llm_gateway"  # {"enabled": bool}: the local AI switch (row 28)
LLM_GATEWAY_CHECK = "llm_gateway_check"  # {"checked_at", "ok", "reason"}
# Row 67, both written by a restore (services/deletion_replay.py).
# {"night": "YYYY-MM-DD", "at", "seq", "taken_back_seq", "ignore_before"}
LAST_RESTORE = "last_restore"
# Row 171, written by app/admin/backlog_source.py; the last good copies from GitHub.
BACKLOG = "backlog_copy"  # {"fetched_at", "files": {path: text}}
BACKLOG_PRS = (
    "backlog_prs"  # {"fetched_at", "complete", "prs": [{"number", "title", "merged_at", "sha"}]}
)
# Row 172: when each of those first ran on the live site; "known" is false after a failed deploy.
BACKLOG_LIVE = "backlog_live"  # {"known", "at": {number: time}}
DELETIONS_HELD = "deletions_held"  # {"items": [...]}: diaries whose new owner isn't here


def _upsert(key: str, value: dict, now: datetime):
    stmt = insert(AdminStatus).values(key=key, value=value, updated_at=now)
    return stmt.on_conflict_do_update(
        index_elements=[AdminStatus.key], set_={"value": value, "updated_at": now}
    )


def get_status(db: Session, key: str) -> dict | None:
    row = db.get(AdminStatus, key)
    return dict(row.value) if row is not None else None


def set_status(db: Session, key: str, value: dict, now: datetime) -> None:
    db.execute(_upsert(key, value, now))


async def get_status_async(db: AsyncSession, key: str) -> dict | None:
    row = await db.get(AdminStatus, key, populate_existing=True)
    return dict(row.value) if row is not None else None


async def set_status_async(db: AsyncSession, key: str, value: dict, now: datetime) -> None:
    await db.execute(_upsert(key, value, now))
