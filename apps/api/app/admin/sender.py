"""Who wrote a Mailbox message, for troubleshooting without writing back (tracker row 123).

Only the IP, country and browser are saved with a message. Everything here is looked up
when the Mailbox opens, so it says how the account is now, in a fixed number of queries
however many people wrote.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Diary, DiaryPermission, Entry, OAuthToken, ScanRun
from app.services.calendar_connection import CalendarState, calendar_state
from app.services.entry_access import FINISHED

# Each browser's text also names the ones below it (Edge says Chrome and Safari).
_BROWSERS = (
    (("Edg/", "EdgA/", "EdgiOS/"), "Edge"),
    (("FxiOS/", "Firefox/"), "Firefox"),
    (("SamsungBrowser/",), "Samsung Internet"),
    (("CriOS/", "Chrome/"), "Chrome"),
    (("Safari/",), "Safari"),
)
# Android's text also says Linux.
_DEVICES = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Macintosh", "Mac"),  # an iPad's Safari says this too, by default
    ("CrOS", "Chromebook"),
    ("Linux", "Linux"),
)


@dataclass(frozen=True)
class DiaryScan:
    name: str
    started_at: datetime | None  # None: never scanned
    status: str | None
    problems: tuple[str, ...]  # what the family is told, never the raw detail


@dataclass(frozen=True)
class SenderAccount:
    calendar: CalendarState
    calendar_lost_at: datetime | None
    published: int
    drafts: int
    shares: int  # own diaries at least one other person is in
    shared_with_them: int
    diaries: tuple[DiaryScan, ...]  # their own, by name


def sender_accounts(db: Session, user_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, SenderAccount]:
    """Each person's account as it is now. Deleted diaries and entries are left out."""
    ids = set(user_ids)
    if not ids:
        return {}
    own = (Diary.owner_user_id.in_(ids), Diary.deleted_at.is_(None))

    tokens = {
        t.user_id: t
        for t in db.scalars(
            select(OAuthToken).where(OAuthToken.user_id.in_(ids), OAuthToken.provider == "google")
        )
    }
    entries: dict[tuple[uuid.UUID, str], int] = {
        (owner, status): n
        for owner, status, n in db.execute(
            select(Diary.owner_user_id, Entry.status, func.count())
            .join(Entry, Entry.diary_id == Diary.id)
            .where(*own, Entry.deleted_at.is_(None))
            .group_by(Diary.owner_user_id, Entry.status)
        )
    }
    shares: dict[uuid.UUID, int] = {
        owner: n
        for owner, n in db.execute(
            select(Diary.owner_user_id, func.count(func.distinct(Diary.id)))
            .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
            .where(*own)
            .group_by(Diary.owner_user_id)
        )
    }
    shared_with: dict[uuid.UUID, int] = {
        person: n
        for person, n in db.execute(
            select(DiaryPermission.user_id, func.count())
            .join(Diary, Diary.id == DiaryPermission.diary_id)
            .where(DiaryPermission.user_id.in_(ids), Diary.deleted_at.is_(None))
            .group_by(DiaryPermission.user_id)
        )
    }
    latest = (
        select(ScanRun.diary_id, ScanRun.started_at, ScanRun.status, ScanRun.errors)
        .join(Diary, Diary.id == ScanRun.diary_id)
        .where(*own)
        .distinct(ScanRun.diary_id)
        .order_by(ScanRun.diary_id, ScanRun.started_at.desc())
        .subquery()
    )
    diaries: defaultdict[uuid.UUID, list[DiaryScan]] = defaultdict(list)
    for owner, name, started_at, status, errors in db.execute(
        select(
            Diary.owner_user_id, Diary.name, latest.c.started_at, latest.c.status, latest.c.errors
        )
        .outerjoin(latest, latest.c.diary_id == Diary.id)
        .where(*own)
        .order_by(Diary.name, Diary.id)
    ):
        problems = tuple(e["message"] for e in errors or [] if e.get("message"))
        diaries[owner].append(DiaryScan(name, started_at, status, problems))

    found = {}
    for user_id in ids:
        token = tokens.get(user_id)
        state = calendar_state(token)
        found[user_id] = SenderAccount(
            calendar=state,
            calendar_lost_at=token.revoked_at if token and state == "lost" else None,
            published=sum(entries.get((user_id, s), 0) for s in FINISHED),
            drafts=entries.get((user_id, "draft"), 0),
            shares=shares.get(user_id, 0),
            shared_with_them=shared_with.get(user_id, 0),
            diaries=tuple(diaries[user_id]),
        )
    return found


def browser_name(user_agent: str | None) -> str:
    """ "Safari on iPhone" from a saved User-Agent."""
    if not user_agent:
        return "browser not recorded"
    name = next((n for marks, n in _BROWSERS if any(m in user_agent for m in marks)), None)
    if name is None:
        return "unknown browser"
    device = next((d for mark, d in _DEVICES if mark in user_agent), None)
    return f"{name} on {device}" if device else name


def country_label(code: str | None) -> str:
    """Cloudflare's country code; XX and T1 are its own, for unknown and Tor.
    https://developers.cloudflare.com/fundamentals/reference/http-headers/#cf-ipcountry"""
    if code is None:
        return "country not recorded"
    return {"XX": "unknown country", "T1": "Tor network"}.get(code, code)
