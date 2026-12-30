""" "Download my data" (row 159): what there is, a ticket for one file, and the file.

Open to somebody whose account is in its last days, and to somebody who hasn't agreed to the
newest terms: both should be able to leave with what is theirs. Design:
docs/superpowers/specs/2026-12-30-data-export-design.md.
"""

from __future__ import annotations

import asyncio
import struct
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import quote

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.auth import get_current_user_within_grace
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import verify_password
from app.core.text import InputModel
from app.middleware.rate_limit import EXPORT_LIMIT, SIGN_IN_AGAIN_LIMIT, limiter
from app.models import AuditLog, SocialIdentity, User
from app.routers.v1.auth import check_google_token
from app.services import download_ticket as tickets
from app.services import signed_in_again, zip_stream
from app.services.avatar import load_avatar
from app.services.email import outbox, templates
from app.services.export import csv_files, files, read_me
from app.services.export.choices import Choices
from app.services.export.contents import build
from app.services.export.files import Overview, Part
from app.services.zip_stream import PhotoFile, SmallFile

router = APIRouter(tags=["export"])
log = structlog.get_logger()

# For everybody together: each one reads and decrypts photos as fast as it can.
MAX_AT_ONCE = 2
DATA_NAME = "Perfect Day data.zip"


class ExportOut(Overview):
    deletes_on: datetime | None  # when the account is erased, if it is being closed
    sign_in_with: Literal["password", "google"]  # what /export/sign-in-again asks for


class AgainIn(InputModel):
    password: str = Field("", max_length=1000)
    id_token: str = Field("", max_length=10_000)


class AgainOut(BaseModel):
    proof: str  # sent along with each ticket, for 15 minutes


class TicketIn(InputModel):
    part: Part
    choices: Choices = Choices()
    proof: str = Field("", max_length=100)


class TicketOut(BaseModel):
    ticket: str  # sent back in a form, never in an address


class ExportFile(BaseModel):
    """What a ticket is for."""

    part: Part
    choices: Choices
    name: str


def _refusal(code: int, name: str, message: str) -> HTTPException:
    return HTTPException(status_code=code, detail={"code": name, "message": message})


def _running() -> HTTPException:
    return _refusal(409, "download_running", "Another download is running.")


def _busy() -> HTTPException:
    return _refusal(409, "exports_busy", "Others are downloading right now.")


@router.get("/export", response_model=ExportOut)
async def what_there_is(
    drafts: bool = True,
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> ExportOut:
    found = await files.overview(db, user, drafts)
    return ExportOut(
        diaries=found.diaries,
        other=found.other,
        deletes_on=user.hard_delete_after if user.deleted_at else None,
        sign_in_with="google" if user.password_hash is None else "password",
    )


@router.post("/export/sign-in-again", response_model=AgainOut)
@limiter.limit(SIGN_IN_AGAIN_LIMIT)
async def sign_in_again(
    request: Request,
    body: AgainIn,
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AgainOut:
    """The password, and only without one Google: a computer is often signed in to Google
    already. Refusals are 403, because the web app takes 401 for an expired session."""
    if user.password_hash is not None:
        if not await run_in_threadpool(verify_password, body.password, user.password_hash):
            raise _refusal(403, "wrong_password", "That password isn't right.")
    elif not body.id_token:
        raise _refusal(403, "wrong_password", "Sign in with Google.")
    else:
        try:
            info = await asyncio.to_thread(
                check_google_token, body.id_token, get_settings().google_client_id
            )
        except Exception:
            raise _refusal(403, "google_failed", "Google sign-in failed.")
        own = await db.scalar(
            select(SocialIdentity.id).where(
                SocialIdentity.user_id == user.id,
                SocialIdentity.provider == "google",
                SocialIdentity.provider_user_id == info["sub"],
            )
        )
        if own is None:
            raise _refusal(403, "other_google_account", "That is another Google account.")
    return AgainOut(proof=await signed_in_again.make(user))


@router.post("/export/ticket", response_model=TicketOut)
@limiter.limit(EXPORT_LIMIT)
async def ask_for_a_file(
    request: Request,
    body: TicketIn,
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TicketOut:
    if not await signed_in_again.holds(user, body.proof):
        raise _refusal(403, "sign_in_again", "Sign in again first.")
    if body.part.kind == "data":
        if not (body.choices.as_json or body.choices.as_csv):
            raise _refusal(422, "nothing_chosen", "Choose JSON or CSV.")
        name = DATA_NAME
    else:
        found = await files.name_of(db, user, body.part, body.choices.drafts)
        if found is None:
            raise _refusal(404, "not_found", "That file isn't there any more.")
        name = found
    if await zip_stream.is_running(user.id):
        raise _running()
    if await zip_stream.all_busy(MAX_AT_ONCE):
        raise _busy()
    what = ExportFile(part=body.part, choices=body.choices, name=name)
    return TicketOut(ticket=await tickets.make(user, what))


def _picture(user: User) -> list[SmallFile]:
    if user.avatar_s3_key is None or user.avatar_dek_ciphertext is None:
        return []
    try:
        jpeg = load_avatar(user.avatar_s3_key, user.avatar_dek_ciphertext, user.id)
    except BotoCoreError, ClientError, InvalidTag, ValueError, struct.error:
        said = "Your profile picture couldn't be read, so it isn't in this file.\r\n"
        return [SmallFile("Profile picture left out.txt", said.encode())]
    return [SmallFile("Profile picture.jpg", jpeg)]


async def _data(db: AsyncSession, user: User, choices: Choices) -> list[SmallFile]:
    export = await build(db, user, choices)

    def write() -> list[SmallFile]:
        made = [read_me.file(choices)]
        if choices.as_json:
            made.append(SmallFile("data.json", export.model_dump_json(indent=2).encode()))
        if choices.as_csv:
            made += csv_files.files(export)
        return made + (_picture(user) if choices.account else [])

    return await run_in_threadpool(write)


async def _tell(db: AsyncSession, user: User) -> None:
    """A record, and once a day an email: somebody else may be at their computer."""
    now = datetime.now(UTC)
    db.add(AuditLog(user_id=user.id, action="data.export"))
    if user.email_verified_at is not None and not await outbox.queued_since(
        db, user.id, outbox.DATA_DOWNLOADED, now - timedelta(days=1)
    ):
        await outbox.enqueue(
            db,
            user_id=user.id,
            to=user.email,
            kind=outbox.DATA_DOWNLOADED,
            rendered=templates.data_downloaded(),
        )
    await db.commit()


def _called(name: str) -> str:
    """The name for any browser: plain letters first, then as it really is."""
    plain = name.encode("ascii", "ignore").decode().strip() or "Perfect Day.zip"
    plain = f"Perfect Day{plain}" if plain.startswith(".") else plain
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


@router.post("/export/file", response_model=None)
async def the_file(
    ticket: str = Form("", max_length=100),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The zip file, for whoever has the ticket: a hidden frame on the page asks for it."""
    found = await tickets.use(db, ticket, ExportFile, closing=True)
    if found is None:
        raise _refusal(status.HTTP_410_GONE, "download_expired", "Ask for the download again.")
    user, what = found
    turn = await zip_stream.take_turn(user.id, shared=MAX_AT_ONCE)
    if turn is None:
        raise _running() if await zip_stream.is_running(user.id) else _busy()
    try:
        inside: Sequence[SmallFile | PhotoFile]
        if what.part.kind == "data":
            inside = await _data(db, user, what.choices)
        else:
            inside = await files.photo_files(db, user, what.part, what.choices.drafts)
        await _tell(db, user)
    except BaseException:
        await zip_stream.end_turn(turn)
        raise
    began, kind, count = time.monotonic(), what.part.kind, len(inside)

    def done(size: int) -> None:
        seconds = round(time.monotonic() - began, 1)
        log.info("data_export_sent", part=kind, files=count, bytes=size, seconds=seconds)

    return StreamingResponse(
        zip_stream.zip_parts(turn, inside, done),
        media_type="application/zip",
        headers={
            "Content-Disposition": _called(what.name),
            "Cache-Control": "private, no-store",
        },
    )
