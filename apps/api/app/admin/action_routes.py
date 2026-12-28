"""Admin panel actions: what admin.sh does, from a browser (tracker row 62).

Every POST checks CSRF. Deletes and plan changes ask for the password again after 15
minutes. Hard deletes need the target typed in (a user's email, a diary's name, an
entry's date) and run the app's own delete code, as admin.sh does, so stored photos,
the avatar and Google access go too. Every action lands in audit_log.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.admin import audit
from app.admin.db import get_sync_session
from app.admin.guards import (
    Admin,
    check_csrf,
    page,
    redirect,
    require_admin,
    require_fresh_password,
)
from app.models import Diary, Entry, User
from app.services import admin_ops

router = APIRouter()
log = structlog.get_logger()

TIERS = ("free", "plus", "family")
PASSWORD_MIN = 8  # the public sign-up's rule (RegisterRequest in routers/v1/auth.py)
HARD_DELETE_FAILED = (
    "Marked for deletion, but removing it failed. The worker's hourly job will finish it; "
    "it shows under Overdue deletes if it doesn't."
)
ADMIN_DELETE_REFUSED = (
    "This is an admin account. The panel doesn't delete admin accounts, so nobody locks "
    "themselves out; use admin.sh on the NUC (scripts/ADMIN_CLI.md)."
)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _not_found(request: Request, admin: Admin) -> Response:
    return page(request, "not_found.html", {}, admin, status_code=404)


def _get_user(db: Session, user_id: str) -> User | None:
    uid = _uuid(user_id)
    return db.get(User, uid) if uid else None


def _get_diary(db: Session, diary_id: str) -> Diary | None:
    did = _uuid(diary_id)
    return db.get(Diary, did) if did else None


def _get_entry(db: Session, entry_id: str) -> Entry | None:
    eid = _uuid(entry_id)
    return db.get(Entry, eid) if eid else None


def _run_hard_delete(run) -> bool:
    try:
        admin_ops.run_hard_delete(run)
        return True
    except Exception as e:
        log.warning("admin_hard_delete_failed", error=type(e).__name__)
        return False


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


@router.get("/users")
def users_list(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    rows = list(db.scalars(select(User).order_by(User.created_at)))
    return page(request, "users.html", {"users": rows, "tiers": TIERS}, admin)


@router.get("/users/new")
def user_new_form(request: Request, admin: Admin = Depends(require_admin)) -> Response:
    return page(request, "user_new.html", {"tiers": TIERS, "error": None, "email": ""}, admin)


@router.post("/users/new")
def user_new(
    request: Request,
    csrf: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    tier: str = Form("free"),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    email = email.strip().lower()

    def refuse(error: str) -> Response:
        ctx = {"tiers": TIERS, "error": error, "email": email}
        return page(request, "user_new.html", ctx, admin, status_code=400)

    if "@" not in email:
        return refuse("Type an email address.")
    if len(password) < PASSWORD_MIN:
        return refuse(f"The password must be at least {PASSWORD_MIN} characters.")
    if tier not in TIERS:
        return refuse("Pick a plan.")
    try:
        # No admin option: new admins are made only with admin.sh users make-admin.
        user = admin_ops.create_user(db, email=email, password=password, tier=tier)
    except admin_ops.AdminOpsError as e:
        return refuse(str(e))
    audit.record(db, admin.user.id, "admin.user.create", "user", user.id, {"tier": tier})
    return redirect("/users")


@router.post("/users/purge-smoke")
def users_purge_smoke(
    request: Request,
    csrf: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    total, full = admin_ops.purge_smoke(db)
    from app.workers.hard_delete import hard_delete_user_now

    failed = [
        uid for uid in full if not _run_hard_delete(lambda uid=uid: hard_delete_user_now(uid))
    ]
    audit.record(db, admin.user.id, "admin.users.purge_smoke", meta={"deleted": total})
    if failed:
        return page(request, "message.html", {"message": HARD_DELETE_FAILED}, admin)
    return redirect("/users")


@router.post("/users/{user_id}/plan")
def user_plan(
    request: Request,
    user_id: str,
    csrf: str = Form(""),
    tier: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    require_fresh_password(admin.session, "/users")
    if tier not in TIERS:
        return page(request, "message.html", {"message": "Unknown plan."}, admin, 400)
    old = admin_ops.set_tier(db, user, tier)
    audit.record(
        db, admin.user.id, "admin.user.set_tier", "user", user.id, {"from": old, "to": tier}
    )
    return redirect("/users")


def _user_delete_page(request, admin, db, user, error=None, status_code=200) -> Response:
    ctx = {"target": user, "summary": admin_ops.user_summary(db, user), "error": error,
           "refused": ADMIN_DELETE_REFUSED if user.is_admin else None}
    return page(request, "user_delete.html", ctx, admin, status_code)


@router.get("/users/{user_id}/delete")
def user_delete_form(
    request: Request,
    user_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    return _user_delete_page(request, admin, db, user)


@router.post("/users/{user_id}/delete")
def user_delete(
    request: Request,
    user_id: str,
    csrf: str = Form(""),
    mode: str = Form(""),
    confirm: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    if user.is_admin:
        return _user_delete_page(request, admin, db, user, ADMIN_DELETE_REFUSED, 400)
    require_fresh_password(admin.session, f"/users/{user.id}/delete")
    now = datetime.now(UTC)
    if mode == "soft":
        try:
            admin_ops.soft_delete_user(db, user, now)
        except admin_ops.AdminOpsError as e:
            return _user_delete_page(request, admin, db, user, str(e), 409)
        audit.record(db, admin.user.id, "admin.user.soft_delete", "user", user.id)
        return redirect("/users")
    if mode != "hard":
        return _user_delete_page(request, admin, db, user, "Pick soft or hard.", 400)
    if confirm.strip().lower() != user.email.lower():
        error = "Type the account's email exactly to delete it for good."
        return _user_delete_page(request, admin, db, user, error, 400)

    try:
        uid = admin_ops.mark_user_for_hard_delete(db, user, now)
    except StaleDataError:
        # A second click: the first one's delete removed the row after we read it.
        db.rollback()
        return _not_found(request, admin)
    audit.record(db, admin.user.id, "admin.user.hard_delete", "user", uid, {"mode": "hard"})
    db.commit()
    from app.workers.hard_delete import hard_delete_user_now

    # Waits for a running hourly pass, as admin.sh does (workers/handover.py).
    if not _run_hard_delete(lambda: hard_delete_user_now(uid)):
        return page(request, "message.html", {"message": HARD_DELETE_FAILED}, admin)
    return redirect("/users")


# ---------------------------------------------------------------------------
# Diaries
# ---------------------------------------------------------------------------


@router.get("/users/{user_id}/diaries")
def diaries_list(
    request: Request,
    user_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    rows = list(
        db.scalars(select(Diary).where(Diary.owner_user_id == user.id).order_by(Diary.created_at))
    )
    return page(request, "diaries.html", {"owner": user, "diaries": rows}, admin)


@router.get("/users/{user_id}/diaries/new")
def diary_new_form(
    request: Request,
    user_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    return page(request, "diary_new.html", {"owner": user, "error": None}, admin)


@router.post("/users/{user_id}/diaries/new")
def diary_new(
    request: Request,
    user_id: str,
    csrf: str = Form(""),
    name: str = Form(""),
    timezone: str = Form("UTC"),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    user = _get_user(db, user_id)
    if user is None:
        return _not_found(request, admin)
    name, timezone = name.strip(), timezone.strip() or "UTC"
    error = None
    if not name:
        error = "Give the diary a name."
    else:
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            error = "Unknown time zone. Use one like America/Los_Angeles."
    if error:
        return page(request, "diary_new.html", {"owner": user, "error": error}, admin, 400)
    diary = admin_ops.create_diary(db, user, name, timezone)
    audit.record(db, admin.user.id, "admin.diary.create", "diary", diary.id)
    return redirect(f"/users/{user.id}/diaries")


def _diary_delete_page(request, admin, db, diary, error=None, status_code=200) -> Response:
    ctx = {"diary": diary, "summary": admin_ops.diary_summary(db, diary), "error": error}
    return page(request, "diary_delete.html", ctx, admin, status_code)


@router.get("/diaries/{diary_id}/delete")
def diary_delete_form(
    request: Request,
    diary_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    diary = _get_diary(db, diary_id)
    if diary is None:
        return _not_found(request, admin)
    return _diary_delete_page(request, admin, db, diary)


@router.post("/diaries/{diary_id}/delete")
def diary_delete(
    request: Request,
    diary_id: str,
    csrf: str = Form(""),
    mode: str = Form(""),
    confirm: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    diary = _get_diary(db, diary_id)
    if diary is None:
        return _not_found(request, admin)
    require_fresh_password(admin.session, f"/diaries/{diary.id}/delete")
    owner_page = f"/users/{diary.owner_user_id}/diaries"
    now = datetime.now(UTC)
    if mode == "soft":
        admin_ops.soft_delete_diary(db, diary, now)
        audit.record(db, admin.user.id, "admin.diary.soft_delete", "diary", diary.id)
        return redirect(owner_page)
    if mode != "hard":
        return _diary_delete_page(request, admin, db, diary, "Pick soft or hard.", 400)
    if confirm.strip() != diary.name:
        error = "Type the diary's name exactly to delete it for good."
        return _diary_delete_page(request, admin, db, diary, error, 400)

    try:
        did = admin_ops.mark_diary_for_hard_delete(db, diary, now)
    except StaleDataError:
        db.rollback()  # a second click, as for users above
        return _not_found(request, admin)
    audit.record(db, admin.user.id, "admin.diary.hard_delete", "diary", did, {"mode": "hard"})
    db.commit()
    from app.workers.hard_delete import hard_delete_diary

    if not _run_hard_delete(lambda: hard_delete_diary(did)):
        return page(request, "message.html", {"message": HARD_DELETE_FAILED}, admin)
    return redirect(owner_page)


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------


@router.get("/diaries/{diary_id}/entries")
def entries_list(
    request: Request,
    diary_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    diary = _get_diary(db, diary_id)
    if diary is None:
        return _not_found(request, admin)
    rows = list(
        db.scalars(
            select(Entry).where(Entry.diary_id == diary.id).order_by(Entry.entry_date.desc())
        )
    )
    return page(request, "entries.html", {"diary": diary, "entries": rows}, admin)


@router.get("/diaries/{diary_id}/entries/new")
def entry_new_form(
    request: Request,
    diary_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    diary = _get_diary(db, diary_id)
    if diary is None:
        return _not_found(request, admin)
    return page(request, "entry_new.html", {"diary": diary, "error": None}, admin)


@router.post("/diaries/{diary_id}/entries/new")
def entry_new(
    request: Request,
    diary_id: str,
    csrf: str = Form(""),
    entry_date: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    diary = _get_diary(db, diary_id)
    if diary is None:
        return _not_found(request, admin)
    try:
        when = date.fromisoformat(entry_date.strip())
    except ValueError:
        ctx = {"diary": diary, "error": "Use a date like 2026-12-05."}
        return page(request, "entry_new.html", ctx, admin, 400)
    entry = admin_ops.create_entry(db, diary, when, title.strip() or None, body or None)
    audit.record(db, admin.user.id, "admin.entry.create", "entry", entry.id)
    return redirect(f"/diaries/{diary.id}/entries")


def _entry_delete_page(request, admin, db, entry, error=None, status_code=200) -> Response:
    diary = db.get(Diary, entry.diary_id)
    ctx = {"entry": entry, "diary": diary, "error": error}
    return page(request, "entry_delete.html", ctx, admin, status_code)


@router.get("/entries/{entry_id}/delete")
def entry_delete_form(
    request: Request,
    entry_id: str,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    entry = _get_entry(db, entry_id)
    if entry is None:
        return _not_found(request, admin)
    return _entry_delete_page(request, admin, db, entry)


@router.post("/entries/{entry_id}/delete")
def entry_delete(
    request: Request,
    entry_id: str,
    csrf: str = Form(""),
    mode: str = Form(""),
    confirm: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    entry = _get_entry(db, entry_id)
    if entry is None:
        return _not_found(request, admin)
    require_fresh_password(admin.session, f"/entries/{entry.id}/delete")
    back = f"/diaries/{entry.diary_id}/entries"
    if mode == "soft":
        admin_ops.soft_delete_entry(db, entry, datetime.now(UTC))
        audit.record(db, admin.user.id, "admin.entry.soft_delete", "entry", entry.id)
        return redirect(back)
    if mode != "hard":
        return _entry_delete_page(request, admin, db, entry, "Pick soft or hard.", 400)
    if confirm.strip() != entry.entry_date.isoformat():
        error = "Type the entry's date (YYYY-MM-DD) exactly to delete it for good."
        return _entry_delete_page(request, admin, db, entry, error, 400)
    eid = entry.id
    admin_ops.hard_delete_entry(db, entry)
    audit.record(db, admin.user.id, "admin.entry.hard_delete", "entry", eid, {"mode": "hard"})
    return redirect(back)
