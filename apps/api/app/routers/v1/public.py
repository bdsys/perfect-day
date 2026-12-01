"""Link-only public API: a wish list opened, claimed and unclaimed by anyone with the link.

These routes never authenticate: no `get_current_user`, no `request.state.user`. A
bearer header changes nothing. Every dead link answers 404 `link_inactive`.
"""

from __future__ import annotations

import uuid
from datetime import date, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import hash_token
from app.middleware.rate_limit import PUBLIC_READ_LIMIT, PUBLIC_WRITE_LIMIT, public_limiter
from app.models import Diary, Party, PartyRsvp, PublicLink, WishList
from app.services.parties import (
    RsvpIn,
    coming_count,
    delete_rsvp,
    load_party,
    rsvp_open,
    upsert_rsvp,
)
from app.services.public_links import LINK_INACTIVE, link_expired, resolve_link
from app.services.wish_lists import claim_item, load_list, shared_by_name, undo_claim

router = APIRouter(prefix="/public", tags=["public"])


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
    place: str | None
    note: str | None
    rsvp_by: date | None
    no_gifts: bool
    cancelled: bool
    rsvp_open: bool
    shared_by: str | None
    coming: int | None
    wish_list: PublicWishListOut | None


class PublicWishListPage(BaseModel):
    kind: Literal["wish_list"]
    wish_list: PublicWishListOut


class PublicPartyPage(BaseModel):
    kind: Literal["party"]
    party: PublicPartyOut


PublicPageOut = Annotated[PublicWishListPage | PublicPartyPage, Field(discriminator="kind")]


class PublicClaimIn(BaseModel):
    # A body-size bound only; claim_item enforces 1-60 characters after trimming.
    name: str = Field(max_length=200)


class PublicClaimOut(BaseModel):
    claim_id: uuid.UUID
    secret: str


class PublicRsvpIn(RsvpIn):
    # Body-size bounds only; check_rsvp enforces the real rules (name 1-60, food note 500).
    name: str | None = Field(default=None, max_length=200)
    food_note: str | None = Field(default=None, max_length=2000)


class PublicRsvpCreated(BaseModel):
    rsvp_id: uuid.UUID
    secret: str


class PublicRsvpOut(BaseModel):
    """A guest's own answer: nobody else's, and never the secret or its hash."""

    name: str
    answer: str
    adults: int
    children: int
    food_note: str | None


def _inactive() -> HTTPException:
    return HTTPException(status_code=404, detail=LINK_INACTIVE)


async def _party_for(db: AsyncSession, link: PublicLink, diary: Diary) -> Party:
    if link.kind != "party":
        raise _inactive()
    try:
        party = await load_party(db, link.target_id)
    except HTTPException:
        raise _inactive() from None
    if party.status != "published" or link_expired(party.party_date, diary.timezone):
        raise _inactive()
    return party


async def _list_for(db: AsyncSession, link: PublicLink, diary: Diary) -> WishList:
    if link.kind == "wish_list":
        try:
            wl = await load_list(db, link.target_id)
        except HTTPException:
            raise _inactive() from None
        if wl.status != "published" or link_expired(wl.list_date, diary.timezone):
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
) -> PublicWishListPage | PublicPartyPage:
    link, diary = await resolve_link(db, token)
    shared_by = await shared_by_name(db, diary.id)
    if link.kind == "wish_list":
        wl = await _list_for(db, link, diary)
        return PublicWishListPage(kind="wish_list", wish_list=_public_list(wl, shared_by))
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
    return PublicPartyPage(
        kind="party",
        party=PublicPartyOut(
            title=party.title,
            party_date=party.party_date,
            start_time=party.start_time,
            end_time=party.end_time,
            place=None if cancelled else party.place,
            note=None if cancelled else party.note,
            rsvp_by=party.rsvp_by,
            no_gifts=party.no_gifts,
            cancelled=cancelled,
            rsvp_open=rsvp_open(party, diary.timezone),
            shared_by=shared_by,
            coming=None if cancelled else coming_count(party),
            wish_list=wish_list,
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
