"""Owner endpoints for sharing a diary: invitations and members."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import ColumnElement, delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state, get_current_user
from app.core.database import get_db
from app.core.security import hash_token
from app.core.text import InputModel
from app.models import Diary, DiaryPermission, Invitation, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.friends import are_friends, make_friends
from app.services.last_looked import LastLooked, diary_day, last_looked_label
from app.services.profile import has_name, member_name, need_a_name
from app.services.read_only import ensure_diary_writable
from app.services.sharing import (
    INVITE_TTL,
    effective_role,
    ensure_editor_allowed,
    ensure_room_for_person,
    lock_diary_sharing,
    mask_email,
    new_invite_token,
    normalize_email,
    person_name,
)
from app.services.tags import end_tags_in_diary
from app.services.tier import limits_for
from app.services.who_can_see import OutsiderOut, from_outside, is_inside

router = APIRouter(prefix="/diaries", tags=["sharing"])

ShareRole = Literal["viewer", "editor"]

invitee_router = APIRouter(prefix="/invitations", tags=["sharing"])


class InvitationCreate(InputModel):
    email: EmailStr
    role: ShareRole = "viewer"


class RolePatch(BaseModel):
    role: ShareRole


class MemberCreate(BaseModel):
    user_id: uuid.UUID
    role: ShareRole = "viewer"


class InvitationOut(BaseModel):
    id: uuid.UUID
    invited_email: str
    role: str
    expires_at: datetime
    status: Literal["pending", "expired"]
    token: str | None = None


class MemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str | None  # only of somebody invited by email: a friend's isn't the owner's to see
    role: str
    effective_role: str
    # null: the owner's plan doesn't show it, or nothing was counted for them yet
    last_looked: LastLooked | None


def _invited(diary: Diary) -> ColumnElement[bool]:
    """For a query on User: they are in *diary* by an invitation its owner sent to their email
    address, not one of an owner before."""
    return exists().where(
        Invitation.diary_id == diary.id,
        Invitation.accepted_by_user_id == User.id,
        Invitation.accepted_at >= diary.owned_since,
    )


def _member_out(
    perm: DiaryPermission, member: User, owner_tier: str, today: date, *, invited: bool
) -> MemberOut:
    return MemberOut(
        user_id=member.id,
        name=person_name(member) if invited else member_name(member),
        email=member.email if invited else None,
        role=perm.role,
        effective_role=effective_role(perm.role, owner_tier),
        last_looked=last_looked_label(perm.last_looked_on, today)
        if limits_for(owner_tier).last_looked
        else None,
    )


def _invitation_out(inv: Invitation, token: str | None = None) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        invited_email=inv.invited_email,
        role=inv.role,
        expires_at=inv.expires_at,
        status="pending" if inv.expires_at > datetime.now(UTC) else "expired",
        token=token,
    )


async def _owner_tier(db: AsyncSession, diary: Diary) -> str:
    tier = (
        await db.execute(select(User.subscription_tier).where(User.id == diary.owner_user_id))
    ).scalar_one_or_none()
    return tier or "free"


async def _ensure_not_member_or_invited(
    db: AsyncSession,
    diary: Diary,
    normalized_email: str,
    *,
    exclude_invitation_id: uuid.UUID | None = None,
) -> None:
    """409 already_member / already_invited. Call under the sharing lock."""
    already_member = (
        await db.execute(
            select(DiaryPermission.id)
            .join(User, User.id == DiaryPermission.user_id)
            .where(
                DiaryPermission.diary_id == diary.id,
                func.lower(User.email) == normalized_email,
            )
        )
    ).first()
    if already_member is not None:
        raise HTTPException(status_code=409, detail="already_member")

    pending = select(Invitation.id).where(
        Invitation.diary_id == diary.id,
        Invitation.invited_email == normalized_email,
        Invitation.accepted_at.is_(None),
        Invitation.expires_at > func.now(),
    )
    if exclude_invitation_id is not None:
        pending = pending.where(Invitation.id != exclude_invitation_id)
    if (await db.execute(pending)).first() is not None:
        raise HTTPException(status_code=409, detail="already_invited")


async def create_invitation(
    db: AsyncSession, diary: Diary, owner: User, email: str, role: str
) -> tuple[Invitation, str]:
    """Check the rules, store the invitation (hash only) and return it with the raw token.

    The one place an invitation is made, so a later email send can hook onto it.
    """
    normalized = normalize_email(email)
    if normalized == normalize_email(owner.email):
        raise HTTPException(status_code=422, detail="cannot_invite_self")

    await lock_diary_sharing(db, diary)
    await _ensure_not_member_or_invited(db, diary, normalized)
    # Anything still listed for this email is expired (a live one was refused above).
    await db.execute(
        delete(Invitation).where(
            Invitation.diary_id == diary.id,
            Invitation.invited_email == normalized,
            Invitation.accepted_at.is_(None),
            Invitation.expires_at <= func.now(),
        )
    )

    owner_tier = await _owner_tier(db, diary)
    if role == "editor":
        ensure_editor_allowed(owner_tier)
    await ensure_room_for_person(db, diary, owner_tier)
    need_a_name(owner)  # the person invited sees who is sharing (row 125)

    raw, hashed = new_invite_token()
    inv = Invitation(
        diary_id=diary.id,
        invited_email=normalized,
        role=role,
        token=hashed,
        expires_at=datetime.now(UTC) + INVITE_TTL,
    )
    db.add(inv)
    await db.flush()
    return inv, raw


async def _get_invitation(db: AsyncSession, diary: Diary, invitation_id: uuid.UUID) -> Invitation:
    # Take the sharing lock before reading, so an accept in flight finishes first and a
    # revoke that loses the race finds the invitation accepted and returns 404.
    await lock_diary_sharing(db, diary)
    inv = (
        await db.execute(
            select(Invitation).where(
                Invitation.id == invitation_id,
                Invitation.diary_id == diary.id,
                Invitation.accepted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="not_found")
    return inv


@router.post(
    "/{diary_id}/invitations", response_model=InvitationOut, status_code=status.HTTP_201_CREATED
)
async def create_invitation_endpoint(
    diary_id: uuid.UUID,
    body: InvitationCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> InvitationOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    inv, raw = await create_invitation(db, diary, user, body.email, body.role)
    return _invitation_out(inv, raw)


@router.get("/{diary_id}/invitations", response_model=list[InvitationOut])
async def list_invitations(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[InvitationOut]:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    rows = (
        (
            await db.execute(
                select(Invitation)
                .where(Invitation.diary_id == diary.id, Invitation.accepted_at.is_(None))
                .order_by(Invitation.created_at.desc(), Invitation.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_invitation_out(i) for i in rows]


@router.delete("/{diary_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_invitation(
    diary_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    inv = await _get_invitation(db, diary, invitation_id)
    await db.delete(inv)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{diary_id}/invitations/{invitation_id}/new-link", response_model=InvitationOut)
async def new_invitation_link(
    diary_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> InvitationOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    inv = await _get_invitation(db, diary, invitation_id)
    owner_tier = await _owner_tier(db, diary)
    expired = inv.expires_at <= datetime.now(UTC)
    if expired:
        # An expired invite no longer holds a seat; a new link takes one again.
        await lock_diary_sharing(db, diary)
        await _ensure_not_member_or_invited(
            db, diary, normalize_email(inv.invited_email), exclude_invitation_id=inv.id
        )
    if inv.role == "editor":
        ensure_editor_allowed(owner_tier)
    if expired:
        await ensure_room_for_person(db, diary, owner_tier, exclude_invitation_id=inv.id)
    need_a_name(user)
    raw, hashed = new_invite_token()
    inv.token = hashed
    inv.expires_at = datetime.now(UTC) + INVITE_TTL
    await db.flush()
    return _invitation_out(inv, raw)


async def _members(db: AsyncSession, diary: Diary) -> list[MemberOut]:
    owner_tier = await _owner_tier(db, diary)
    rows = (
        await db.execute(
            select(DiaryPermission, User, _invited(diary))
            .join(User, User.id == DiaryPermission.user_id)
            .where(DiaryPermission.diary_id == diary.id)
        )
    ).all()
    today = diary_day(diary.timezone, datetime.now(UTC))
    out = [_member_out(p, u, owner_tier, today, invited=i) for p, u, i in rows]
    return sorted(out, key=lambda m: m.name.lower())


@router.post("/{diary_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
async def add_friend(
    diary_id: uuid.UUID,
    body: MemberCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> MemberOut:
    """Share the diary with a friend by name (row 147). They are in at once: they agreed to be
    friends, the bell tells them, and they can leave. Someone who isn't a friend is a 404.
    They have a name, so nothing of the owner's shows their email address instead of one."""
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    if not await are_friends(db, user.id, body.user_id):
        raise HTTPException(status_code=404, detail="not_found")
    friend = await db.get_one(User, body.user_id)
    if not has_name(friend):  # the owner couldn't tell who they let in
        raise HTTPException(status_code=409, detail="friend_has_no_name")
    await lock_diary_sharing(db, diary)
    # An invite still waiting for them is answered by this, and held a place in the limit.
    await db.execute(
        delete(Invitation).where(
            Invitation.diary_id == diary.id,
            Invitation.invited_email == normalize_email(friend.email),
            Invitation.accepted_at.is_(None),
        )
    )
    await _ensure_not_member_or_invited(db, diary, normalize_email(friend.email))
    owner_tier = await _owner_tier(db, diary)
    if body.role == "editor":
        ensure_editor_allowed(owner_tier)
    await ensure_room_for_person(db, diary, owner_tier)
    need_a_name(user)
    perm = DiaryPermission(
        diary_id=diary.id, user_id=friend.id, role=body.role, added_by_user_id=user.id
    )
    db.add(perm)
    await db.flush()
    invited = bool(await db.scalar(select(_invited(diary)).where(User.id == friend.id)))
    today = diary_day(diary.timezone, datetime.now(UTC))
    return _member_out(perm, friend, owner_tier, today, invited=invited)


@router.get("/{diary_id}/permissions", response_model=list[MemberOut])
async def list_members(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[MemberOut]:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    return await _members(db, diary)


async def _get_permission(db: AsyncSession, diary: Diary, user_id: uuid.UUID) -> DiaryPermission:
    perm = (
        await db.execute(
            select(DiaryPermission).where(
                DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if perm is None:
        raise HTTPException(status_code=404, detail="not_found")
    return perm


@router.patch("/{diary_id}/permissions/{user_id}", response_model=MemberOut)
async def change_member_role(
    diary_id: uuid.UUID,
    user_id: uuid.UUID,
    body: RolePatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> MemberOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    perm = await _get_permission(db, diary, user_id)
    owner_tier = await _owner_tier(db, diary)
    if body.role == "editor":
        ensure_editor_allowed(owner_tier)
        if perm.role != "editor":
            # "Just for us" entries they can see from now on are no news for their phone.
            perm.entries_notified_at = datetime.now(tz=UTC)
    perm.role = body.role
    await db.flush()
    member, invited = (
        await db.execute(select(User, _invited(diary)).where(User.id == user_id))
    ).one()
    today = diary_day(diary.timezone, datetime.now(UTC))
    return _member_out(perm, member, owner_tier, today, invited=invited)


@router.delete("/{diary_id}/permissions/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    diary_id: uuid.UUID,
    user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The owner removes anyone; a member removes only themself (leaving)."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role is not None and user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    # Lock the diary row before the permission row, the order the hand-over at the
    # hard delete takes them in (workers/handover.py); the reverse could deadlock.
    # A hand-over that committed first has already removed the recipient's row: 404.
    # FOR NO KEY UPDATE still waits for the hand-over's FOR UPDATE, without blocking
    # the KEY SHARE locks that inserting entries into this diary take.
    await db.execute(
        select(Diary)
        .where(Diary.id == diary.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    perm = await _get_permission(db, diary, user_id)
    await db.delete(perm)
    await end_tags_in_diary(db, diary.id, user_id)
    if diary.handover_to_user_id == user_id:
        diary.handover_to_user_id = None
    await db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _own_diary(diary_id: uuid.UUID, user: User, db: AsyncSession) -> Diary:
    """404 for everybody else, those in the diary too: they aren't told there is such a list."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role is not None:
        raise HTTPException(status_code=404, detail="not_found")
    return diary


@router.get("/{diary_id}/outside", response_model=list[OutsiderOut])
async def list_outside(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[OutsiderOut]:
    """Who from outside the diary is tagged in it, and in what (row 152)."""
    return await from_outside(db, await _own_diary(diary_id, user, db))


class OutsiderIn(BaseModel):
    user_id: uuid.UUID  # in the body: addresses end up in logs


@router.post("/{diary_id}/outside/remove", status_code=status.HTTP_204_NO_CONTENT)
async def remove_outside(
    diary_id: uuid.UUID,
    body: OutsiderIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Take their tag off every entry of the diary, one in the trash too. They stay a friend.
    Also in a diary that is read-only now: closing always works."""
    diary = await _own_diary(diary_id, user, db)
    # Somebody who joined since keeps every published entry, tag or not.
    if await is_inside(db, diary, body.user_id) or not await end_tags_in_diary(
        db, diary.id, body.user_id
    ):
        raise HTTPException(status_code=404, detail="not_tagged")


class InvitePreviewOut(BaseModel):
    diary_id: uuid.UUID
    diary_name: str
    owner_name: str
    role: str
    status: Literal["pending", "member", "owner"]


class InviteAcceptOut(BaseModel):
    diary_id: uuid.UUID


def _invite_error(
    status_code: int, code: str, details: dict[str, str | None] | None = None
) -> HTTPException:
    detail: dict[str, object] = {"code": code}
    if details is not None:
        detail["details"] = details
    return HTTPException(status_code=status_code, detail=detail)


async def _resolve_invitation(
    db: AsyncSession, token: str, user: User, *, lock: bool = False
) -> tuple[Invitation, Diary, Literal["pending", "member", "owner"], str]:
    """Apply the invite rules in order; return (invitation, diary, status, role to show).

    Raises the 404/403/410 invite errors. Nothing about the diary leaves here for a
    caller whose email does not match or is not confirmed.
    """
    query = select(Invitation).where(Invitation.token == hash_token(token))
    inv = (await db.execute(query)).scalar_one_or_none()
    if inv is None:
        raise _invite_error(404, "invite_not_found")
    diary = (
        await db.execute(select(Diary).where(Diary.id == inv.diary_id, Diary.deleted_at.is_(None)))
    ).scalar_one_or_none()
    if diary is None:
        raise _invite_error(404, "invite_not_found")
    if lock:
        # Same order as revoke and new-link: the diary's sharing lock first, then the row
        # lock, so accept and revoke are strictly ordered and cannot deadlock.
        await lock_diary_sharing(db, diary)
        inv = (
            await db.execute(query.with_for_update().execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if inv is None:
            raise _invite_error(404, "invite_not_found")

    if diary.owner_user_id == user.id:
        return inv, diary, "owner", "owner"
    perm = (
        await db.execute(
            select(DiaryPermission).where(
                DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if perm is not None:
        return inv, diary, "member", perm.role
    if inv.accepted_at is not None:
        raise _invite_error(404, "invite_not_found")

    owner = (await db.execute(select(User).where(User.id == diary.owner_user_id))).scalar_one()
    # Someone who isn't the invitee gets no full email address, only a display name or a mask.
    owner_label = (owner.display_name or "").strip() or None  # the page says it another way
    if normalize_email(user.email) != normalize_email(inv.invited_email):
        raise _invite_error(
            403,
            "invite_wrong_email",
            {"masked_email": mask_email(inv.invited_email), "owner_name": owner_label},
        )
    # A password sign-up never proved the address (row 98): it must be confirmed first.
    # After the email match, so a wrong-email visitor learns nothing more; no diary name.
    if user.email_verified_at is None:
        raise _invite_error(403, "invite_email_unconfirmed", {"owner_name": owner_label})
    if inv.expires_at <= datetime.now(UTC):
        raise _invite_error(410, "invite_expired", {"owner_name": owner_label})
    return inv, diary, "pending", inv.role


@router.post("/{diary_id}/handover/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_handover(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The person a departing owner chose for the diary says no; it will be deleted."""
    diary = (
        await db.execute(
            select(Diary)
            .where(Diary.id == diary_id, Diary.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if diary is None or diary.handover_to_user_id != user.id:
        raise HTTPException(status_code=404, detail="not_found")
    owner = (await db.execute(select(User).where(User.id == diary.owner_user_id))).scalar_one()
    if deletion_state(owner) != "pending":
        raise HTTPException(status_code=404, detail="not_found")
    diary.handover_to_user_id = None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@invitee_router.get("/{token}", response_model=InvitePreviewOut)
async def look_at_invitation(
    token: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> InvitePreviewOut:
    inv, diary, state, role = await _resolve_invitation(db, token, user)
    owner = (await db.execute(select(User).where(User.id == diary.owner_user_id))).scalar_one()
    return InvitePreviewOut(
        diary_id=diary.id,
        diary_name=diary.name,
        owner_name=member_name(owner),
        role=role,
        status=state,
    )


@invitee_router.post("/{token}/accept", response_model=InviteAcceptOut)
async def accept_invitation(
    token: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> InviteAcceptOut:
    inv, diary, state, _ = await _resolve_invitation(db, token, user, lock=True)
    if state == "pending":
        db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=inv.role))
        inv.accepted_at = datetime.now(UTC)
        inv.accepted_by_user_id = user.id
        # Saying yes to the diary is saying yes to its owner (row 147, Andrew 2026-12-28).
        await make_friends(db, diary.owner_user_id, user.id)
        await db.flush()
    return InviteAcceptOut(diary_id=diary.id)
