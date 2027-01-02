"""Link-only public API: wish lists, invitations and photo requests, used by anyone with
the link. Guests claim gifts, answer invitations and send photos.

These routes never authenticate: no `get_current_user`, no `request.state.user`. A
bearer header changes nothing. Every dead link answers 404 `link_inactive`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import hash_token
from app.core.text import InputModel
from app.middleware.rate_limit import (
    PUBLIC_READ_LIMIT,
    PUBLIC_UPLOAD_LIMIT,
    PUBLIC_WRITE_LIMIT,
    public_limiter,
)
from app.models import (
    Diary,
    GuestPhoto,
    GuestPhotoSender,
    Party,
    PartyRsvp,
    PhotoRequest,
    PublicLink,
    WishList,
)
from app.routers.v1.photos import read_capped_bytearray
from app.services import guest_photos as guest
from app.services.parties import (
    RsvpIn,
    coming_count,
    delete_rsvp,
    load_party,
    party_instants,
    photos_open,
    rsvp_open,
    upsert_rsvp,
)
from app.services.party_polls import (
    PollAnswerIn,
    PollAnswerOut,
    QuestionOut,
    poll_out,
    questions_out,
)
from app.services.photo_requests import request_live
from app.services.photo_shares import public_share_view
from app.services.photos import ALLOWED_MIME, detect_mime
from app.services.public_links import LINK_INACTIVE, link_expired, resolve_link
from app.services.wish_lists import claim_item, load_list, shared_by_name, undo_claim

router = APIRouter(prefix="/public", tags=["public"])

# At most this many guest uploads held in memory per API process. Each holds its body
# (up to 50 MB) and, while it is stored, the encrypted copy: about 100 MB at most.
# Taken without waiting: when none is free the guest's page retries in a few seconds.
GUEST_UPLOAD_SLOTS = asyncio.Semaphore(3)
BUSY_RETRY_SECONDS = 5
# How long a guest upload's body may take to arrive. Neither Caddy nor uvicorn limits
# it, so without this a body trickled in slowly would hold a slot for ever. 50 MB in
# five minutes is about 1.4 Mbit/s: a phone on weak party Wi-Fi still makes it.
GUEST_BODY_READ_SECONDS = 300


def _now() -> datetime:
    """The clock for this router; tests replace it."""
    return datetime.now(tz=UTC)


class PublicItemOut(BaseModel):
    id: uuid.UUID
    name: str
    url: str | None
    note: str | None
    many: bool
    taken: bool
    claim_count: int


class PublicWishListOut(BaseModel):
    title: str
    list_date: date
    pasted_list_url: str | None
    shared_by: str | None
    items: list[PublicItemOut]


class PublicPartyOut(BaseModel):
    title: str
    party_date: date
    start_time: time
    end_time: time | None
    # Row 107, for Add to Calendar: the same start and end as UTC instants.
    starts_at: datetime
    ends_at: datetime | None
    place: str | None
    # Row 107, for Get Directions. Null on invitations made before, and once cancelled.
    address: str | None
    note: str | None
    rsvp_by: date | None
    no_gifts: bool
    cancelled: bool
    rsvp_open: bool
    photos_open: bool
    shared_by: str | None
    coming: int | None
    wish_list: PublicWishListOut | None
    questions: list[QuestionOut] | None


class PublicWishListPage(BaseModel):
    kind: Literal["wish_list"]
    wish_list: PublicWishListOut


class PublicPartyPage(BaseModel):
    kind: Literal["party"]
    party: PublicPartyOut


class PublicPhotoRequestOut(BaseModel):
    day: date
    shared_by: str | None


class PublicPhotoRequestPage(BaseModel):
    kind: Literal["photo_request"]
    photo_request: PublicPhotoRequestOut


class PublicPhotoShareOut(BaseModel):
    """All a signed-out visitor learns about sent photos: no image, entry, diary or place."""

    shared_by: str | None
    photo_count: int
    state: Literal["open", "opened"]


class PublicPhotoSharePage(BaseModel):
    kind: Literal["photo_share"]
    photo_share: PublicPhotoShareOut


PublicPageOut = Annotated[
    PublicWishListPage | PublicPartyPage | PublicPhotoRequestPage | PublicPhotoSharePage,
    Field(discriminator="kind"),
]


class PublicClaimIn(InputModel):
    # A body-size bound only; claim_item enforces 1-60 characters after trimming.
    name: str = Field(max_length=200)


class PublicClaimOut(BaseModel):
    claim_id: uuid.UUID
    secret: str


class PublicPollAnswerIn(PollAnswerIn):
    # Body-size bounds only; check_poll enforces the real rules.
    choice_ids: list[uuid.UUID] = Field(default=[], max_length=10)
    text: str | None = Field(default=None, max_length=2000)


class PublicRsvpIn(RsvpIn):
    # Body-size bounds only; check_rsvp enforces the real rules (name 1-60, food note 500).
    name: str | None = Field(default=None, max_length=200)
    food_note: str | None = Field(default=None, max_length=2000)
    poll: list[PublicPollAnswerIn] | None = Field(default=None, max_length=10)  # type: ignore[assignment]


class PublicRsvpCreated(BaseModel):
    rsvp_id: uuid.UUID
    secret: str


class PublicSenderIn(InputModel):
    # A body-size bound only; create_sender enforces 1-60 characters after trimming.
    name: str = Field(max_length=200)


class PublicSenderCreated(BaseModel):
    sender_id: uuid.UUID
    secret: str


class PublicGuestPhotoCreated(BaseModel):
    id: uuid.UUID
    status: str  # "processing", or what has become of a photo that was sent before


class PublicGuestPhotoOut(BaseModel):
    id: uuid.UUID
    status: str
    created_at: datetime


class PublicSenderPhotosOut(BaseModel):
    """A sender's own photos: nobody else's, and never the diary's."""

    name: str
    photos: list[PublicGuestPhotoOut]


class PublicRsvpOut(BaseModel):
    """A guest's own answer: nobody else's, and never the secret or its hash."""

    name: str
    answer: str
    adults: int
    children: int
    food_note: str | None
    poll: list[PollAnswerOut]


def _inactive() -> HTTPException:
    return HTTPException(status_code=404, detail=LINK_INACTIVE)


async def _party_for(db: AsyncSession, link: PublicLink, diary: Diary) -> Party:
    if link.kind != "party":
        raise _inactive()
    try:
        party = await load_party(db, link.target_id)
    except HTTPException:
        raise _inactive() from None
    if party.status != "published" or link_expired(party.party_date, diary.timezone, _now()):
        raise _inactive()
    return party


async def _list_for(db: AsyncSession, link: PublicLink, diary: Diary) -> WishList:
    if link.kind == "wish_list":
        try:
            wl = await load_list(db, link.target_id)
        except HTTPException:
            raise _inactive() from None
        if wl.status != "published" or link_expired(wl.list_date, diary.timezone, _now()):
            raise _inactive()
        return wl
    # A party token reaches only the party's attached, published list, and not once
    # the party is cancelled. Queried explicitly: the relationship is not eager-loaded.
    party = await _party_for(db, link, diary)
    if party.cancelled_at is not None or party.wish_list_id is None:
        raise _inactive()
    try:
        wl = await load_list(db, party.wish_list_id)
    except HTTPException:
        raise _inactive() from None
    if wl.status != "published":
        raise _inactive()
    return wl


async def _live_party(db: AsyncSession, token: str) -> tuple[Party, Diary]:
    """The party behind a token, or 404 `link_inactive` for any dead state."""
    link, diary = await resolve_link(db, token)
    return await _party_for(db, link, diary), diary


async def _request_for(db: AsyncSession, link: PublicLink) -> PhotoRequest:
    if link.kind != "photo_request":
        raise _inactive()
    req = (
        await db.execute(select(PhotoRequest).where(PhotoRequest.id == link.target_id))
    ).scalar_one_or_none()
    if req is None or not request_live(req, _now()):
        raise _inactive()
    return req


async def _live_target(
    db: AsyncSession, token: str, *, uploading: bool = False
) -> tuple[Party | PhotoRequest, Diary]:
    """The party or photo request behind a token that takes photos.

    404 `link_inactive` for any dead state (a wish list's token included). With
    *uploading*, 409 `photos_closed` while a live party's photos are not open (before
    its start, or once cancelled). The sender's own list, thumbnails and delete pass
    uploading=False: they work as long as the link does.
    """
    link, diary = await resolve_link(db, token)
    if link.kind == "photo_request":
        return await _request_for(db, link), diary
    party = await _party_for(db, link, diary)
    if uploading and not photos_open(party, diary.timezone, _now()):
        raise HTTPException(status_code=409, detail="photos_closed")
    return party, diary


def _link_ids(target: Party | PhotoRequest) -> dict[str, uuid.UUID | None]:
    if isinstance(target, Party):
        return {"party_id": target.id, "request_id": None}
    return {"party_id": None, "request_id": target.id}


async def _live_list(db: AsyncSession, token: str) -> tuple[WishList, Diary]:
    """The wish list behind a wish-list token, or a party token's attached list."""
    link, diary = await resolve_link(db, token)
    return await _list_for(db, link, diary), diary


def _public_list(wl: WishList, shared_by: str | None) -> PublicWishListOut:
    items = []
    for i in wl.items:
        n = len(i.claims)
        # Same rule as the in-app serializer (services.wish_lists.item_out).
        items.append(
            PublicItemOut(
                id=i.id,
                name=i.name,
                url=i.url,
                note=i.note,
                many=i.many,
                taken=(not i.many) and n >= 1,
                claim_count=n,
            )
        )
    return PublicWishListOut(
        title=wl.title,
        list_date=wl.list_date,
        pasted_list_url=wl.pasted_list_url,
        shared_by=shared_by,
        items=items,
    )


@router.get("/{token}", response_model=PublicPageOut)
@public_limiter.limit(PUBLIC_READ_LIMIT)
async def read_public_page(
    request: Request, token: str, db: AsyncSession = Depends(get_db, scope="function")
) -> PublicWishListPage | PublicPartyPage | PublicPhotoRequestPage | PublicPhotoSharePage:
    link, diary = await resolve_link(db, token)
    if link.kind == "photo_share":
        name, count, state = await public_share_view(db, token, _now())
        return PublicPhotoSharePage(
            kind="photo_share",
            photo_share=PublicPhotoShareOut(shared_by=name, photo_count=count, state=state),
        )
    shared_by = await shared_by_name(db, diary.id)
    if link.kind == "wish_list":
        wl = await _list_for(db, link, diary)
        return PublicWishListPage(kind="wish_list", wish_list=_public_list(wl, shared_by))
    if link.kind == "photo_request":
        req = await _request_for(db, link)
        return PublicPhotoRequestPage(
            kind="photo_request",
            photo_request=PublicPhotoRequestOut(day=req.day, shared_by=shared_by),
        )
    party = await _party_for(db, link, diary)
    cancelled = party.cancelled_at is not None
    wish_list = None
    if not cancelled and party.wish_list_id is not None:
        try:
            attached = await load_list(db, party.wish_list_id)
        except HTTPException:
            attached = None
        if attached is not None and attached.status == "published":
            wish_list = _public_list(attached, shared_by)
    starts_at, ends_at = party_instants(party, diary.timezone)
    return PublicPartyPage(
        kind="party",
        party=PublicPartyOut(
            title=party.title,
            party_date=party.party_date,
            start_time=party.start_time,
            end_time=party.end_time,
            starts_at=starts_at,
            ends_at=ends_at,
            place=None if cancelled else party.place,
            address=None if cancelled else party.address,
            note=None if cancelled else party.note,
            rsvp_by=party.rsvp_by,
            no_gifts=party.no_gifts,
            cancelled=cancelled,
            rsvp_open=rsvp_open(party, diary.timezone, _now()),
            photos_open=photos_open(party, diary.timezone, _now()),
            shared_by=shared_by,
            coming=None if cancelled else coming_count(party),
            wish_list=wish_list,
            questions=None if cancelled else questions_out(party),
        ),
    )


@router.post("/{token}/items/{item_id}/claims", response_model=PublicClaimOut, status_code=201)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_claim(
    request: Request,
    token: str,
    item_id: uuid.UUID,
    body: PublicClaimIn,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicClaimOut:
    wl, _ = await _live_list(db, token)
    if item_id not in {i.id for i in wl.items}:
        raise HTTPException(status_code=404, detail=LINK_INACTIVE)
    claim, secret = await claim_item(db, item_id, name=body.name)
    await db.commit()
    assert secret is not None
    return PublicClaimOut(claim_id=claim.id, secret=secret)


@router.delete("/{token}/claims/{claim_id}", status_code=204)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_undo(
    request: Request,
    token: str,
    claim_id: uuid.UUID,
    x_claim_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    wl, _ = await _live_list(db, token)
    claim_ids = {c.id for i in wl.items for c in i.claims}
    if claim_id not in claim_ids:
        raise HTTPException(status_code=404, detail="claim_not_found")
    await undo_claim(db, claim_id, secret=x_claim_secret)
    await db.commit()
    return Response(status_code=204)


def _own_rsvp(party: Party, secret: str | None) -> PartyRsvp:
    """The guest's own answer by secret, or 404 `rsvp_not_found`. Looked up by hash within
    this party, so another party's secret finds nothing."""
    if secret:
        digest = hash_token(secret)
        for r in party.rsvps:
            if r.secret_hash == digest:
                return r
    raise HTTPException(status_code=404, detail="rsvp_not_found")


def _rsvp_out(r: PartyRsvp) -> PublicRsvpOut:
    return PublicRsvpOut(
        name=r.name or "",
        answer=r.answer,
        adults=r.adults,
        children=r.children,
        food_note=r.food_note,
        poll=poll_out(r),
    )


@router.post("/{token}/rsvps", response_model=PublicRsvpCreated, status_code=201)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_rsvp_create(
    request: Request,
    token: str,
    body: PublicRsvpIn,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicRsvpCreated:
    party, diary = await _live_party(db, token)
    rsvp, secret = await upsert_rsvp(db, party, diary, body)
    await db.commit()
    assert secret is not None
    return PublicRsvpCreated(rsvp_id=rsvp.id, secret=secret)


@router.get("/{token}/rsvp", response_model=PublicRsvpOut)
@public_limiter.limit(PUBLIC_READ_LIMIT)
async def public_rsvp_read(
    request: Request,
    token: str,
    x_rsvp_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicRsvpOut:
    party, _ = await _live_party(db, token)
    return _rsvp_out(_own_rsvp(party, x_rsvp_secret))


@router.post("/{token}/rsvp", response_model=PublicRsvpOut)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_rsvp_change(
    request: Request,
    token: str,
    body: PublicRsvpIn,
    x_rsvp_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicRsvpOut:
    party, diary = await _live_party(db, token)
    # Without a secret upsert_rsvp would make a new answer; this route only changes one.
    _own_rsvp(party, x_rsvp_secret)
    rsvp, _ = await upsert_rsvp(db, party, diary, body, secret=x_rsvp_secret)
    out = _rsvp_out(rsvp)
    await db.commit()
    return out


@router.delete("/{token}/rsvp", status_code=204)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_rsvp_delete(
    request: Request,
    token: str,
    x_rsvp_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    party, _ = await _live_party(db, token)
    await delete_rsvp(db, party, secret=x_rsvp_secret)
    await db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Guest photos: senders, uploads and each sender's own photos
# ---------------------------------------------------------------------------


@router.post("/{token}/photo-senders", response_model=PublicSenderCreated, status_code=201)
@public_limiter.limit(PUBLIC_UPLOAD_LIMIT)
async def public_photo_sender_create(
    request: Request,
    token: str,
    body: PublicSenderIn,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicSenderCreated:
    target, diary = await _live_target(db, token, uploading=True)
    sender, secret = await guest.create_sender(
        db,
        diary,
        party=target if isinstance(target, Party) else None,
        request=target if isinstance(target, PhotoRequest) else None,
        name=body.name,
    )
    out = PublicSenderCreated(sender_id=sender.id, secret=secret)
    await db.commit()
    return out


def _busy() -> HTTPException:
    return HTTPException(
        status_code=503, detail="busy", headers={"Retry-After": str(BUSY_RETRY_SECONDS)}
    )


async def upload_slot() -> AsyncIterator[None]:
    """Take one of GUEST_UPLOAD_SLOTS without waiting, or answer 503 busy.

    This is a dependency so the refusal happens before slowapi's `limit()` wrapper:
    FastAPI resolves dependencies first, and the wrapper counts a hit only when it
    runs, around the handler. A busy 503 therefore never uses up the per-IP limit (the
    page retries a busy file up to 5 times, from an IP the whole party shares). The
    slot is released when the request ends, whatever way it ends.
    """
    if GUEST_UPLOAD_SLOTS.locked():
        raise _busy()
    await GUEST_UPLOAD_SLOTS.acquire()
    try:
        yield
    finally:
        GUEST_UPLOAD_SLOTS.release()


@router.post("/{token}/photos", response_model=PublicGuestPhotoCreated, status_code=201)
@public_limiter.limit(PUBLIC_UPLOAD_LIMIT)
async def public_photo_upload(
    request: Request,
    token: str,
    _slot: None = Depends(upload_slot),
    x_photo_secret: str | None = Header(default=None),
    x_upload_id: uuid.UUID | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicGuestPhotoCreated:
    """Store a photo sent as the raw request body, for the worker to re-encode.

    The handler takes no body parameter on purpose, as `photos.upload_photo`: a form
    parameter makes the framework spool the whole body to disk, in plaintext, before
    any check runs. In order:

    1. the link and the sender, from the path and X-Photo-Secret alone, so someone
       with no link or no secret never gets a body read (404, 409 `photos_closed`);
    2. the transaction ends, so no database connection idles in one during the read;
    3. the body, in memory only up to MAX_BYTES (413) and within
       GUEST_BODY_READ_SECONDS (408 `body_timeout`);
    4. the link and sender again (either may have gone during the read);
    5. X-Upload-Id: a photo this sender has sent with it before is the answer;
    6. its type, sniffed from the bytes (415);
    7. the store, under the diary lock and the caps.
    All of it holds one of GUEST_UPLOAD_SLOTS.

    X-Upload-Id is a random id the page makes per picked photo and repeats when it sends
    that photo again, because it can lose the answer to a request that worked (row 163). A
    repeat is answered with the first photo, also when the sender, the link or the diary is
    full. With an empty body it asks whether the photo arrived: the photo if it is stored,
    else the 415 any empty body gets.
    """
    from app.workers import guest_photos as worker

    target, _ = await _live_target(db, token, uploading=True)
    await guest.own_sender(db, **_link_ids(target), secret=x_photo_secret)
    await db.rollback()

    try:
        async with asyncio.timeout(GUEST_BODY_READ_SECONDS):
            data = await read_capped_bytearray(request)
    except TimeoutError:
        raise HTTPException(status_code=408, detail="body_timeout") from None

    target, diary = await _live_target(db, token, uploading=True)
    sender = await guest.own_sender(db, **_link_ids(target), secret=x_photo_secret)
    if x_upload_id is not None:
        before = await guest.photo_of_upload(db, sender.id, x_upload_id)
        if before is not None:
            return PublicGuestPhotoCreated(id=before.id, status=before.status)
    if detect_mime(bytes(data[:32])) not in ALLOWED_MIME:
        raise HTTPException(status_code=415, detail="unsupported_mime")
    gp, is_new = await guest.store_upload(db, diary, sender, data, x_upload_id)
    del data
    if not is_new:  # another copy got there first: its photo is not ours to queue or discard
        return PublicGuestPhotoCreated(id=gp.id, status=gp.status)
    try:
        await db.commit()
    except BaseException:
        await guest.discard_upload(gp)
        raise
    worker.queue_guest_photo(gp.id)
    return PublicGuestPhotoCreated(id=gp.id, status="processing")


async def _sender_photo(
    db: AsyncSession, sender: GuestPhotoSender, photo_id: uuid.UUID, *, lock: bool = False
) -> GuestPhoto:
    q = select(GuestPhoto).where(GuestPhoto.id == photo_id, GuestPhoto.sender_id == sender.id)
    if lock:
        q = q.with_for_update()
    gp = (await db.execute(q)).scalar_one_or_none()
    if gp is None:
        raise HTTPException(status_code=404, detail="not_found")
    return gp


@router.get("/{token}/photos", response_model=PublicSenderPhotosOut)
@public_limiter.limit(PUBLIC_READ_LIMIT)
async def public_photo_list(
    request: Request,
    token: str,
    x_photo_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PublicSenderPhotosOut:
    target, _ = await _live_target(db, token)
    sender = await guest.own_sender(db, **_link_ids(target), secret=x_photo_secret)
    rows = (
        (
            await db.execute(
                select(GuestPhoto)
                .where(GuestPhoto.sender_id == sender.id)
                .order_by(GuestPhoto.created_at.desc(), GuestPhoto.id)
            )
        )
        .scalars()
        .all()
    )
    return PublicSenderPhotosOut(
        name=sender.name,
        photos=[
            PublicGuestPhotoOut(id=r.id, status=r.status, created_at=r.created_at) for r in rows
        ],
    )


@router.get("/{token}/photos/{photo_id}/thumb")
@public_limiter.limit(PUBLIC_READ_LIMIT)
async def public_photo_thumb(
    request: Request,
    token: str,
    photo_id: uuid.UUID,
    x_photo_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    target, _ = await _live_target(db, token)
    sender = await guest.own_sender(db, **_link_ids(target), secret=x_photo_secret)
    gp = await _sender_photo(db, sender, photo_id)
    if gp.status not in ("ready", "added") or not gp.thumbnail_s3_key:
        raise HTTPException(status_code=404, detail="not_found")
    jpeg = await run_in_threadpool(guest.load_guest_image, gp, "thumb")
    return Response(content=jpeg, media_type="image/jpeg")


@router.delete("/{token}/photos/{photo_id}", status_code=204)
@public_limiter.limit(PUBLIC_WRITE_LIMIT)
async def public_photo_delete(
    request: Request,
    token: str,
    photo_id: uuid.UUID,
    x_photo_secret: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """Delete one of the sender's own photos: its objects first, then the row. A photo
    the parent has added to the diary is kept (409 `photo_kept`)."""
    target, _ = await _live_target(db, token)
    sender = await guest.own_sender(db, **_link_ids(target), secret=x_photo_secret)
    gp = await _sender_photo(db, sender, photo_id, lock=True)
    if gp.status == "added":
        raise HTTPException(status_code=409, detail="photo_kept")
    await run_in_threadpool(guest.delete_guest_objects, gp)
    await db.delete(gp)
    await db.commit()
    return Response(status_code=204)
