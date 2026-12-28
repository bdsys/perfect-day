"""Parties (shown as "Invitation"): the owner's and editors' endpoints; viewers read
published ones."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, Party, PartyQuestion, PartyRsvp, PublicLink, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.friends import FriendIn
from app.services.friend_sends import send_page
from app.services.parties import (
    PartyCreate,
    PartyOut,
    PartyPatch,
    PartySummaryOut,
    RsvpIn,
    check_attachable,
    check_times,
    delete_rsvp,
    ensure_party_allowed,
    load_party,
    party_out,
    upsert_rsvp,
)
from app.services.party_polls import (
    QuestionIn,
    QuestionPatch,
    add_question,
    change_question,
    load_question,
)
from app.services.public_links import create_link, ensure_owner_display_name, revoke_links
from app.services.read_only import ensure_diary_writable

router = APIRouter(tags=["parties"])


def _require_manager(role: str | None) -> None:
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")


async def _open_party(
    db: AsyncSession, party_id: uuid.UUID, user: User, *, lock: bool = False
) -> tuple[Party, Diary, str | None]:
    """The party, its diary and the caller's role. A viewer asking for a draft gets 404."""
    party = await load_party(db, party_id, lock=lock)
    diary, role = await _get_diary_or_404(party.diary_id, user, db)
    if role == "viewer" and party.status != "published":
        raise HTTPException(status_code=404, detail="not_found")
    return party, diary, role


async def _manage_party(
    db: AsyncSession,
    party_id: uuid.UUID,
    user: User,
    *,
    writable: bool = True,
    lock: bool = False,
) -> tuple[Party, Diary, str | None]:
    party, diary, role = await _open_party(db, party_id, user, lock=lock)
    _require_manager(role)
    if writable:
        await ensure_diary_writable(db, diary)
    return party, diary, role


def _clean(v: str | None) -> str | None:
    return v or None


async def _set_gifts(
    db: AsyncSession, party: Party, *, wish_list_id: uuid.UUID | None, no_gifts: bool | None
) -> None:
    """Attaching a list clears "no gifts", and "no gifts" detaches the list."""
    if no_gifts and wish_list_id is not None:
        raise HTTPException(status_code=422, detail="gifts_conflict")
    if wish_list_id is not None:
        await check_attachable(db, party, wish_list_id)
        party.wish_list_id = wish_list_id
        party.no_gifts = False
    elif no_gifts:
        party.wish_list_id = None
        party.no_gifts = True
    elif no_gifts is False:
        party.no_gifts = False


@router.post(
    "/diaries/{diary_id}/parties",
    response_model=PartyOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_party(
    diary_id: uuid.UUID,
    body: PartyCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    _require_manager(role)
    await ensure_diary_writable(db, diary)
    check_times(body.start_time, body.end_time)
    await ensure_party_allowed(db, diary)
    party = Party(
        diary_id=diary.id,
        title=body.title,
        party_date=body.party_date,
        start_time=body.start_time,
        end_time=body.end_time,
        place=_clean(body.place),
        address=_clean(body.address),
        note=_clean(body.note),
        rsvp_by=body.rsvp_by,
        no_gifts=False,
        created_by_user_id=user.id,
    )
    await _set_gifts(db, party, wish_list_id=body.wish_list_id, no_gifts=body.no_gifts)
    db.add(party)
    await db.flush()
    out = await party_out(db, await load_party(db, party.id), diary, caller=user, manager=True)
    await db.commit()
    return out


@router.get("/diaries/{diary_id}/parties", response_model=list[PartySummaryOut])
async def list_parties(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PartySummaryOut]:
    _, role = await _get_diary_or_404(diary_id, user, db)
    stmt = (
        select(Party)
        .where(Party.diary_id == diary_id)
        .order_by(Party.party_date, Party.start_time, Party.created_at)
    )
    if role == "viewer":
        stmt = stmt.where(Party.status == "published")
    return [
        PartySummaryOut(
            id=p.id,
            diary_id=p.diary_id,
            title=p.title,
            party_date=p.party_date,
            start_time=p.start_time,
            status=p.status,
            cancelled=p.cancelled_at is not None,
        )
        for p in (await db.execute(stmt)).scalars()
    ]


@router.get("/parties/{party_id}", response_model=PartyOut)
async def get_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, role = await _open_party(db, party_id, user)
    return await party_out(db, party, diary, caller=user, manager=role != "viewer")


@router.patch("/parties/{party_id}", response_model=PartyOut)
async def patch_party(
    party_id: uuid.UUID,
    body: PartyPatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user)
    sent = body.model_fields_set
    if body.title is not None:
        party.title = body.title
    if body.party_date is not None:
        party.party_date = body.party_date
    if body.start_time is not None:
        party.start_time = body.start_time
    if "end_time" in sent:
        party.end_time = body.end_time
    check_times(party.start_time, party.end_time)
    if "place" in sent:
        party.place = _clean(body.place)
    if "address" in sent:
        party.address = _clean(body.address)
    if "note" in sent:
        party.note = _clean(body.note)
    if "rsvp_by" in sent:
        party.rsvp_by = body.rsvp_by
    if "wish_list_id" in sent or "no_gifts" in sent:
        await _set_gifts(db, party, wish_list_id=body.wish_list_id, no_gifts=body.no_gifts)
        if "wish_list_id" in sent and body.wish_list_id is None:
            party.wish_list_id = None  # an explicit null detaches the list
    await db.flush()
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.delete("/parties/{party_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    party, _, _ = await _manage_party(db, party_id, user, writable=False)
    await revoke_links(db, kind="party", target_id=party.id)
    # Nothing may point at a dead target, so the rows go, not just the tokens.
    await db.execute(
        delete(PublicLink).where(PublicLink.kind == "party", PublicLink.target_id == party.id)
    )
    await db.execute(delete(Party).where(Party.id == party.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/parties/{party_id}/publish", response_model=PartyOut)
async def publish_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, role = await _manage_party(db, party_id, user, lock=True)
    if party.status != "published":
        await ensure_owner_display_name(db, diary, caller_is_owner=role is None)
        party.status = "published"
        party.published_at = datetime.now(tz=UTC)
        await create_link(db, diary_id=party.diary_id, kind="party", target_id=party.id)
    # Already published: leave the link alone (it may be in a group chat); link/new
    # is the only way to replace it.
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/unpublish", response_model=PartyOut)
async def unpublish_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, writable=False, lock=True)
    party.status = "draft"
    party.published_at = None
    await revoke_links(db, kind="party", target_id=party.id)
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/cancel", response_model=PartyOut)
async def cancel_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, writable=False, lock=True)
    if party.cancelled_at is None:
        party.cancelled_at = datetime.now(tz=UTC)
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/uncancel", response_model=PartyOut)
async def uncancel_party(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, lock=True)
    party.cancelled_at = None
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/link/off", response_model=PartyOut)
async def link_off(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, writable=False, lock=True)
    await revoke_links(db, kind="party", target_id=party.id)
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/link/new", response_model=PartyOut)
async def link_new(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, lock=True)
    if party.status != "published":
        raise HTTPException(status_code=409, detail="party_not_published")
    await create_link(db, diary_id=party.diary_id, kind="party", target_id=party.id)
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/send", response_model=PartyOut)
async def send_to_friend(
    party_id: uuid.UUID,
    body: FriendIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    """Tell a friend about the published invitation: their bell opens its page."""
    party, diary, _ = await _manage_party(db, party_id, user, lock=True)
    await send_page(db, party, diary, user, body.user_id)
    out = await party_out(db, party, diary, caller=user, manager=True)
    await db.commit()
    return out


@router.post("/parties/{party_id}/rsvp", response_model=PartyOut)
async def post_rsvp(
    party_id: uuid.UUID,
    body: RsvpIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    """Any member answers once; answering again changes it. Allowed on read-only diaries."""
    party, diary, role = await _open_party(db, party_id, user)
    if party.status != "published":
        raise HTTPException(status_code=409, detail="party_not_published")
    await upsert_rsvp(db, party, diary, body, user=user)
    fresh = await load_party(db, party.id)
    out = await party_out(db, fresh, diary, caller=user, manager=role != "viewer")
    await db.commit()
    return out


@router.delete("/parties/{party_id}/rsvp", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_rsvp(
    party_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    party, _, _ = await _open_party(db, party_id, user)
    await delete_rsvp(db, party, user=user)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/party-rsvps/{rsvp_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_rsvp(
    rsvp_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The parent (or an editor) removes any answer. Allowed on read-only diaries."""
    party_id = (
        await db.execute(select(PartyRsvp.party_id).where(PartyRsvp.id == rsvp_id))
    ).scalar_one_or_none()
    if party_id is None:
        raise HTTPException(status_code=404, detail="rsvp_not_found")
    party, _, _ = await _manage_party(db, party_id, user, writable=False)
    await delete_rsvp(db, party, rsvp_id=rsvp_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/parties/{party_id}/questions",
    response_model=PartyOut,
    status_code=status.HTTP_201_CREATED,
)
async def post_question(
    party_id: uuid.UUID,
    body: QuestionIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, _ = await _manage_party(db, party_id, user, lock=True)
    await add_question(db, party, body)
    out = await party_out(db, await load_party(db, party.id), diary, caller=user, manager=True)
    await db.commit()
    return out


async def _manage_question(
    db: AsyncSession, question_id: uuid.UUID, user: User
) -> tuple[Party, Diary, PartyQuestion]:
    """The question's party, locked, for a manager who may write; 404 if it is gone."""
    party_id = (
        await db.execute(select(PartyQuestion.party_id).where(PartyQuestion.id == question_id))
    ).scalar_one_or_none()
    if party_id is None:
        raise HTTPException(status_code=404, detail="not_found")
    party, diary, _ = await _manage_party(db, party_id, user, lock=True)
    # Loaded after the lock, so a question deleted meanwhile is a 404, not a stale row.
    return party, diary, await load_question(db, question_id)


@router.patch("/party-questions/{question_id}", response_model=PartyOut)
async def patch_question(
    question_id: uuid.UUID,
    body: QuestionPatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PartyOut:
    party, diary, question = await _manage_question(db, question_id, user)
    await change_question(db, question, body)
    out = await party_out(db, await load_party(db, party.id), diary, caller=user, manager=True)
    await db.commit()
    return out


@router.delete("/party-questions/{question_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_question(
    question_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    _, _, question = await _manage_question(db, question_id, user)
    await db.delete(question)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
