"""Guest photos: pictures people with no account send through a party or photo-request link.

They come from strangers onto a small shared home server, and they are usually of a
child, so:
- every picture is re-encoded to a plain JPEG with no metadata (no location, no camera);
- a picture too big to decode safely is refused from its header, before any pixel is
  unpacked (only one re-encode runs at a time, see `app.workers.guest_photos`);
- every object is encrypted under its own data key, wrapped for the diary (not the
  owner), so handing the diary over needs no re-wrap;
- every path that refuses or deletes a photo removes its objects.

Async functions here do not commit; routers do. Storage helpers are sync (boto3).
"""

from __future__ import annotations

import asyncio
import math
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta, tzinfo
from io import BytesIO
from typing import Literal
from zoneinfo import ZoneInfo

import structlog
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.photo_crypto import (
    PURPOSE_FULL,
    PURPOSE_THUMB,
    PURPOSE_UPLOAD,
    decrypt_stream,
    encrypt_stream,
    encrypt_to_buffer,
    generate_dek,
    unwrap_dek,
    wrap_dek,
)
from app.core.security import hash_token
from app.models import (
    Diary,
    Entry,
    EntryPhoto,
    GuestPhoto,
    GuestPhotoSender,
    Party,
    Photo,
    PhotoRequest,
    User,
)
from app.services.parties import MAX_NAME_LENGTH
from app.services.photo_ingest import UnsupportedPhoto, ingest_photo
from app.services.photo_limits import ensure_photo_room
from app.services.photos import (
    ALLOWED_MIME,
    delete_object,
    detect_mime,
    get_object_bytes,
    parse_exif,
    put_object_bytes,
)
from app.services.storage import storage_out

log = structlog.get_logger()

# Re-encoding.
GUEST_LONGEST_EDGE = 4096
GUEST_MAX_PIXELS_OTHER = 60_000_000
GUEST_JPEG_QUALITY = 90
# A progressive or multi-scan JPEG is decoded by buffering every DCT coefficient of the
# whole picture at full size (about 2 bytes per sample), whatever the draft scale. Cap
# its samples from the header: 24 MP in RGB, 18 MP in CMYK.
GUEST_MAX_PROGRESSIVE_SAMPLES = 72_000_000

# Caps.
MAX_PER_SENDER = 20
MAX_PER_LINK = 200
MAX_PENDING_PER_DIARY = 500
PENDING_STATUSES = ("processing", "ready")

# Review.
DELETE_AFTER_DAYS = 30
STUCK_AFTER = timedelta(minutes=15)
MAX_DECODE_ATTEMPTS = 3

# Which decoder may open each sniffed type. Pinning it means the pixel check below sees
# the format the bytes really are, and no other plugin gets a go at a stranger's file.
_DECODERS: dict[str, tuple[str, ...]] = {
    "image/jpeg": ("JPEG", "MPO"),
    "image/png": ("PNG",),
    "image/gif": ("GIF",),
    "image/webp": ("WEBP",),
    # The ftyp brands overlap (an AVIF may say mif1); both openers read only the header.
    "image/heic": ("HEIF", "AVIF"),
    "image/heif": ("HEIF", "AVIF"),
    "image/avif": ("AVIF", "HEIF"),
}

ImageKind = Literal["full", "thumb"]


# ---------------------------------------------------------------------------
# Re-encoding (sync, pure)
# ---------------------------------------------------------------------------


def _has_alpha(img) -> bool:
    return img.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in img.info


_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}  # not DHT, JPG, DAC
_STANDALONE_MARKERS = frozenset({0x01, *range(0xD0, 0xD8)})  # TEM, RST0-7: no length


def _jpeg_buffers_whole_image(data: bytes | bytearray) -> bool:
    """True when libjpeg must buffer the whole picture's coefficients to decode it.

    That is a progressive frame, or a first scan holding fewer components than the
    frame (a sequential file with one scan per component): libjpeg's own test for
    "multiple scans". Read from the markers before the first scan, so nothing is
    decoded. A file that cannot be walked counts as True.
    """
    i, frame_components = 2, None
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return True
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in _STANDALONE_MARKERS:
            i += 2
            continue
        length = (data[i + 2] << 8) | data[i + 3]
        if marker in _SOF_MARKERS:
            if marker not in (0xC0, 0xC1, 0xC3, 0xC5, 0xC7, 0xC9, 0xCB, 0xCD, 0xCF):
                return True  # progressive (SOF2, SOF6, SOF10, SOF14)
            if i + 10 > len(data):
                return True
            frame_components = data[i + 9]
        elif marker == 0xDA:
            if frame_components is None or i + 5 > len(data):
                return True
            return data[i + 4] < frame_components
        i += 2 + length
    return True


def _draft_box(width: int, height: int) -> tuple[int, int]:
    """The JPEG draft box: the photo's own shape with its long side GUEST_LONGEST_EDGE.

    A JPEG decodes at 1/2, 1/4 or 1/8 only when both sides fit the box that many times,
    so a square 4096 box never reduces a panorama (its short side is under 4096). This
    box lets it reduce by the largest step that still leaves the long side >= 4096.
    """
    edge = GUEST_LONGEST_EDGE
    if width >= height:
        return edge, max(1, math.ceil(edge * height / width))
    return max(1, math.ceil(edge * width / height)), edge


_LOSSLESS_SOF = frozenset({0xC3, 0xC7, 0xCB, 0xCF})


def _jpeg_is_lossless(data: bytes | bytearray) -> bool:
    """True when a frame header before the first scan is lossless (SOF3, SOF7, SOF11,
    SOF15). Lossless decoding ignores draft()'s scaling, so it always unpacks the whole
    picture; no phone or camera makes these. The walk skips junk between segments the
    way Pillow's opener does, so it reaches every frame header Pillow read."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            i += 1  # junk between segments
            continue
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
        elif marker in _STANDALONE_MARKERS or marker in (0x00, 0xD8):
            i += 2
        elif marker in (0xDA, 0xD9):  # first scan, or end of image
            return False
        else:
            if marker in _LOSSLESS_SOF:
                return True
            i += 2 + ((data[i + 2] << 8) | data[i + 3])
    return False


def reencode_guest_photo(
    data: bytes, zone: tzinfo | None = None
) -> tuple[bytes, datetime | None]:
    """An upright JPEG of *data*, at most GUEST_LONGEST_EDGE on its long side, with no
    metadata at all, and the time the photo says it was taken (in *zone*, if it names none:
    photos.parse_exif).

    Raises UnsupportedPhoto for anything that is not an allowed picture, a non-JPEG over
    GUEST_MAX_PIXELS_OTHER (refused from its header, before any decode), and any decode
    failure (truncated files and Pillow's own DecompressionBombError included).
    """
    mime = detect_mime(data[:32])
    if mime not in ALLOWED_MIME:
        raise UnsupportedPhoto(mime or "unknown")

    import pillow_heif  # type: ignore[import-untyped]
    from PIL import Image, ImageOps

    pillow_heif.register_heif_opener()
    try:
        with Image.open(BytesIO(data), formats=list(_DECODERS[mime])) as img:
            # Image.open has read only the header. JPEGs decode at a reduced scale (draft,
            # below), so the cap is for every other format, checked before anything loads.
            width, height = img.size
            if img.format not in ("JPEG", "MPO") and width * height > GUEST_MAX_PIXELS_OTHER:
                raise UnsupportedPhoto(mime)
            if img.format in ("JPEG", "MPO") and _jpeg_is_lossless(data):
                raise UnsupportedPhoto(mime)  # draft() cannot reduce it
            if (
                img.format in ("JPEG", "MPO")
                and width * height * len(img.getbands()) > GUEST_MAX_PROGRESSIVE_SAMPLES
                and (img.info.get("progressive") or _jpeg_buffers_whole_image(data))
            ):
                # draft() cannot bound these: refuse before it and before load().
                raise UnsupportedPhoto(mime)
            # Read the time before anything is stripped. After the check on purpose: a
            # PNG's EXIF can sit after its pixels, and reading it then decodes the image.
            taken_at = parse_exif(data, zone)["taken_at"]
            if img.format in ("JPEG", "MPO"):
                img.draft("RGB", _draft_box(width, height))
            img.load()  # a GIF or MPO stays on its first frame

            # Shrink first, so the copies below are at most 16 MP however big the source
            # was. The box is square, so shrinking before turning upright gives the same
            # size. Palette and other modes are converted first: they would resize badly.
            pic: Image.Image = img
            if _has_alpha(pic):
                if pic.mode != "RGBA":
                    pic = pic.convert("RGBA")
            elif pic.mode not in ("RGB", "L"):
                pic = pic.convert("RGB")
            pic.thumbnail((GUEST_LONGEST_EDGE, GUEST_LONGEST_EDGE), Image.Resampling.LANCZOS)
            upright = ImageOps.exif_transpose(pic)
            if upright.mode == "RGBA":
                # Transparent areas become white rather than black.
                rgb = Image.new("RGB", upright.size, (255, 255, 255))
                rgb.paste(upright, mask=upright.getchannel("A"))
            else:
                rgb = upright if upright.mode == "RGB" else upright.convert("RGB")
            rgb.info = {}  # nothing from the source rides along
            out = BytesIO()
            # No exif / icc_profile / xmp argument: the file carries no metadata.
            rgb.save(out, format="JPEG", quality=GUEST_JPEG_QUALITY)
            return out.getvalue(), taken_at
    except UnsupportedPhoto:
        raise
    except Exception as exc:  # any decode failure, incl. Image.DecompressionBombError
        raise UnsupportedPhoto(mime) from exc


# ---------------------------------------------------------------------------
# Storage (sync)
# ---------------------------------------------------------------------------


def guest_key(diary_id: uuid.UUID, guest_photo_id: uuid.UUID, part: str) -> str:
    """`guest/{diary}/{id}_upload.enc`, `guest/{diary}/{id}.enc`, `guest/{diary}/{id}_thumb.enc`."""
    suffix = {"upload": "_upload", "full": "", "thumb": "_thumb"}[part]
    return f"guest/{diary_id}/{guest_photo_id}{suffix}.enc"


def delete_guest_objects(gp: GuestPhoto) -> None:
    """Delete every object of this guest photo: the ones the row names, and the three
    keys its objects always have, so a run that stored an object and died before saving
    its key leaves nothing behind. Deleting a missing object is not an error. Storage
    errors are raised: the caller keeps the row when this fails, so it can try again."""
    keys = {guest_key(gp.diary_id, gp.id, part) for part in ("upload", "full", "thumb")}
    keys |= {k for k in (gp.upload_s3_key, gp.s3_key, gp.thumbnail_s3_key) if k}
    for key in sorted(keys):
        delete_object(key)


def load_guest_image(gp: GuestPhoto, kind: ImageKind) -> bytes:
    """The decrypted re-encoded JPEG (`full`) or its thumbnail. LookupError if the row
    has no such object (still processing, failed, or already added to the diary)."""
    key = gp.s3_key if kind == "full" else gp.thumbnail_s3_key
    if not key:
        raise LookupError(kind)
    dek = unwrap_dek(gp.dek_ciphertext, gp.diary_id)
    purpose = PURPOSE_FULL if kind == "full" else PURPOSE_THUMB
    return decrypt_stream(get_object_bytes(key), dek, purpose)


def load_upload(gp: GuestPhoto) -> bytes:
    """The decrypted upload, exactly as the guest sent it."""
    if not gp.upload_s3_key:
        raise LookupError("upload")
    dek = unwrap_dek(gp.dek_ciphertext, gp.diary_id)
    return decrypt_stream(get_object_bytes(gp.upload_s3_key), dek, PURPOSE_UPLOAD)


def store_outputs(gp: GuestPhoto, jpeg: bytes, thumb: bytes) -> tuple[str, str]:
    """Encrypt and store the re-encoded image and thumbnail; returns (full_key, thumb_key).

    The upload, the image and the thumbnail share the photo's data key; each is
    encrypted under its own purpose, so no two share a subkey and nonce.
    """
    dek = unwrap_dek(gp.dek_ciphertext, gp.diary_id)
    full_key = guest_key(gp.diary_id, gp.id, "full")
    thumb_key = guest_key(gp.diary_id, gp.id, "thumb")
    put_object_bytes(full_key, encrypt_stream(jpeg, dek, PURPOSE_FULL))
    put_object_bytes(thumb_key, encrypt_stream(thumb, dek, PURPOSE_THUMB))
    return full_key, thumb_key


def _delete_quietly(key: str) -> None:
    try:
        delete_object(key)
    except Exception as exc:  # noqa: BLE001
        # Class only: the key names the diary. Diary hard delete scrubs the prefix.
        log.warning("guest_photo_object_delete_failed", error_class=type(exc).__name__)


# ---------------------------------------------------------------------------
# Senders
# ---------------------------------------------------------------------------


def clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not 1 <= len(cleaned) <= MAX_NAME_LENGTH:
        raise HTTPException(status_code=422, detail="invalid_name")
    return cleaned


async def create_sender(
    db: AsyncSession,
    diary: Diary,
    *,
    party: Party | None,
    request: PhotoRequest | None,
    name: str,
) -> tuple[GuestPhotoSender, str]:
    """A new sender on one link. Returns the row and the raw secret (only its hash is
    kept). The caller has checked the link is live and open. Does not commit."""
    if (party is None) == (request is None):
        raise ValueError("create_sender needs exactly one of party or request")
    cleaned = clean_name(name)
    secret = secrets.token_urlsafe(24)
    sender = GuestPhotoSender(
        diary_id=diary.id,
        party_id=party.id if party is not None else None,
        photo_request_id=request.id if request is not None else None,
        source_kind="party" if party is not None else "photo_request",
        name=cleaned,
        secret_hash=hash_token(secret),
    )
    db.add(sender)
    await db.flush()
    return sender, secret


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="sender_not_found")


async def own_sender(
    db: AsyncSession,
    *,
    party_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
    secret: str | None,
) -> GuestPhotoSender:
    """The sender whose secret this is, looked up only among this link's senders, so a
    secret from another link finds nothing. 404 `sender_not_found` otherwise."""
    if (party_id is None) == (request_id is None):
        raise ValueError("own_sender needs exactly one of party_id or request_id")
    if not secret:
        raise _not_found()
    q = select(GuestPhotoSender).where(GuestPhotoSender.secret_hash == hash_token(secret))
    if party_id is not None:
        q = q.where(GuestPhotoSender.party_id == party_id)
    else:
        q = q.where(GuestPhotoSender.photo_request_id == request_id)
    sender = (await db.execute(q)).scalar_one_or_none()
    if sender is None:
        raise _not_found()
    return sender


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------


async def _count(db: AsyncSession, *where) -> int:
    q = (
        select(func.count())
        .select_from(GuestPhoto)
        .join(GuestPhotoSender, GuestPhotoSender.id == GuestPhoto.sender_id)
    )
    return (await db.execute(q.where(*where))).scalar_one()


async def _check_caps(db: AsyncSession, diary: Diary, sender: GuestPhotoSender) -> None:
    """409 when a cap is reached. The caller holds the diary row lock."""
    if await _count(db, GuestPhoto.sender_id == sender.id) >= MAX_PER_SENDER:
        raise HTTPException(status_code=409, detail="sender_full")
    if sender.party_id is not None:
        same_link = GuestPhotoSender.party_id == sender.party_id
    else:
        same_link = GuestPhotoSender.photo_request_id == sender.photo_request_id
    if await _count(db, same_link) >= MAX_PER_LINK:
        raise HTTPException(status_code=409, detail="link_full")
    pending = await _count(
        db, GuestPhoto.diary_id == diary.id, GuestPhoto.status.in_(PENDING_STATUSES)
    )
    if pending >= MAX_PENDING_PER_DIARY:
        raise HTTPException(status_code=409, detail="diary_full")
    # The owner's photo storage, with what is waiting. The same code: a guest is never told
    # about the owner's plan. The check that decides is the one when the parent adds a photo.
    owner = await db.get(User, diary.owner_user_id)
    if owner is not None:
        waiting = (
            await db.execute(
                select(func.coalesce(func.sum(GuestPhoto.bytes), 0)).where(
                    GuestPhoto.diary_id == diary.id, GuestPhoto.status.in_(PENDING_STATUSES)
                )
            )
        ).scalar_one()
        storage = await storage_out(db, owner)
        if storage.used_bytes + int(waiting) >= storage.limit_bytes:
            raise HTTPException(status_code=409, detail="diary_full")


async def photo_of_upload(
    db: AsyncSession, sender_id: uuid.UUID, upload_id: uuid.UUID
) -> GuestPhoto | None:
    """The photo an earlier copy of this upload stored, if any. Only this sender's: somebody
    else's id finds nothing."""
    return (
        await db.execute(
            select(GuestPhoto).where(
                GuestPhoto.sender_id == sender_id, GuestPhoto.upload_id == upload_id
            )
        )
    ).scalar_one_or_none()


async def store_upload(
    db: AsyncSession,
    diary: Diary,
    sender: GuestPhotoSender,
    data: bytes | bytearray,
    upload_id: uuid.UUID | None = None,
) -> tuple[GuestPhoto, bool]:
    """Encrypt and store the upload, then take a place under the caps. Does not commit.
    Returns the photo, and whether it is new.

    The object is stored before the diary row is locked (a slow store would otherwise
    hold the lock), and deleted again if the caps refuse or anything else fails. The
    caller has checked the type, the size and the link; the worker re-encodes later.

    Another copy with the same *upload_id* may have been stored since the caller looked. Under
    the lock that is certain, so the second copy then gives its object up and answers with the
    first photo. This comes before the caps: that photo has its place, maybe the last one.
    """
    gp_id = uuid.uuid4()
    dek = generate_dek()
    key = guest_key(diary.id, gp_id, "upload")
    # Encrypted straight into one buffer: the upload's peak is its body plus this copy.
    # In the executor: 50 MB of AES-GCM would otherwise stall every other request.
    loop = asyncio.get_running_loop()
    blob = await loop.run_in_executor(None, encrypt_to_buffer, data, dek, PURPOSE_UPLOAD)
    await loop.run_in_executor(None, put_object_bytes, key, blob)
    del blob
    try:
        # Two uploads must not both take the last place: count under the diary's lock.
        await db.execute(select(Diary.id).where(Diary.id == diary.id).with_for_update())
        before = await photo_of_upload(db, sender.id, upload_id) if upload_id else None
        if before is None:
            await _check_caps(db, diary, sender)
            gp = GuestPhoto(
                id=gp_id,
                diary_id=diary.id,
                sender_id=sender.id,
                status="processing",
                upload_s3_key=key,
                dek_ciphertext=wrap_dek(dek, diary.id),
                upload_id=upload_id,
            )
            db.add(gp)
            await db.flush()
            return gp, True
    except BaseException:
        await loop.run_in_executor(None, _delete_quietly, key)
        raise
    await loop.run_in_executor(None, _delete_quietly, key)
    return before, False


async def discard_upload(gp: GuestPhoto) -> None:
    """Delete an upload whose row was never committed (the commit failed)."""
    if gp.upload_s3_key:
        await asyncio.get_running_loop().run_in_executor(None, _delete_quietly, gp.upload_s3_key)


# ---------------------------------------------------------------------------
# The review queue
# ---------------------------------------------------------------------------


class GuestPhotoOut(BaseModel):
    id: uuid.UUID
    sender_name: str
    source_kind: Literal["party", "photo_request"]
    source_title: str | None  # the party's title; None once it is deleted
    source_day: date | None  # the day a photo request asked for
    taken_at: datetime | None
    suggested_date: date
    created_at: datetime
    delete_after: date


class GuestPhotoQueueOut(BaseModel):
    photos: list[GuestPhotoOut]
    processing: int  # sent and being prepared; not yet in `photos`


class GuestPhotosWaitingOut(BaseModel):
    waiting: int
    first_delete_after: date


def delete_after(created_at: datetime, diary_tz: str) -> date:
    """The local day an unreviewed photo goes: the diary's date at the instant the sweep
    deletes it, 30 x 24 hours after the upload. Across a clock change that can be a day
    before "the upload's local date + 30"."""
    gone_at = created_at.astimezone(UTC) + timedelta(days=DELETE_AFTER_DAYS)
    return gone_at.astimezone(ZoneInfo(diary_tz)).date()


def guest_photo_out(
    gp: GuestPhoto,
    diary: Diary,
    sender: GuestPhotoSender,
    party: Party | None = None,
    request: PhotoRequest | None = None,
) -> GuestPhotoOut:
    tz = ZoneInfo(diary.timezone)
    if gp.taken_at is not None:
        suggested = gp.taken_at.astimezone(tz).date()
    elif party is not None:
        suggested = party.party_date
    elif request is not None:
        suggested = request.day
    else:
        suggested = gp.created_at.astimezone(tz).date()
    return GuestPhotoOut(
        id=gp.id,
        sender_name=sender.name,
        source_kind=sender.source_kind,  # type: ignore[arg-type]
        source_title=party.title if party is not None else None,
        source_day=request.day if request is not None else None,
        taken_at=gp.taken_at,
        suggested_date=suggested,
        created_at=gp.created_at,
        delete_after=delete_after(gp.created_at, diary.timezone),
    )


async def review_photos(
    db: AsyncSession, diaries: list[Diary]
) -> list[tuple[uuid.UUID, GuestPhotoOut]]:
    """The ready photos of *diaries*, newest first, each with its diary's id. The caller
    passes only diaries whose manager is asking."""
    if not diaries:
        return []
    by_id = {d.id: d for d in diaries}
    rows = await db.execute(
        select(GuestPhoto, GuestPhotoSender, Party, PhotoRequest)
        .join(GuestPhotoSender, GuestPhotoSender.id == GuestPhoto.sender_id)
        .outerjoin(Party, Party.id == GuestPhotoSender.party_id)
        .outerjoin(PhotoRequest, PhotoRequest.id == GuestPhotoSender.photo_request_id)
        .where(GuestPhoto.diary_id.in_(by_id), GuestPhoto.status == "ready")
        .order_by(GuestPhoto.created_at.desc(), GuestPhoto.id)
    )
    return [
        (gp.diary_id, guest_photo_out(gp, by_id[gp.diary_id], s, p, r))
        for gp, s, p, r in rows.all()
    ]


async def processing_count(db: AsyncSession, diaries: list[Diary]) -> int:
    """How many photos sent to *diaries* are still being prepared."""
    if not diaries:
        return 0
    return (
        await db.execute(
            select(func.count())
            .select_from(GuestPhoto)
            .where(
                GuestPhoto.diary_id.in_([d.id for d in diaries]),
                GuestPhoto.status == "processing",
            )
        )
    ).scalar_one()


async def review_queue(db: AsyncSession, diary: Diary) -> GuestPhotoQueueOut:
    """The diary's ready photos, newest first, and how many are still being prepared."""
    return GuestPhotoQueueOut(
        photos=[photo for _, photo in await review_photos(db, [diary])],
        processing=await processing_count(db, [diary]),
    )


async def waiting_for_diaries(
    db: AsyncSession, diaries: list[Diary]
) -> dict[uuid.UUID, GuestPhotosWaitingOut]:
    """The banner data for *diaries*, from one grouped query. Diaries with no ready
    photo are left out. The caller passes only diaries whose manager is asking."""
    if not diaries:
        return {}
    rows = await db.execute(
        select(GuestPhoto.diary_id, func.count(), func.min(GuestPhoto.created_at))
        .where(GuestPhoto.diary_id.in_([d.id for d in diaries]), GuestPhoto.status == "ready")
        .group_by(GuestPhoto.diary_id)
    )
    by_id = {d.id: d for d in diaries}
    return {
        diary_id: GuestPhotosWaitingOut(
            waiting=count, first_delete_after=delete_after(oldest, by_id[diary_id].timezone)
        )
        for diary_id, count, oldest in rows.all()
    }


# ---------------------------------------------------------------------------
# Adding to a diary, deleting
# ---------------------------------------------------------------------------


async def add_to_entry(
    db: AsyncSession,
    gp: GuestPhoto,
    diary: Diary,
    *,
    entry_id: uuid.UUID | None,
    entry_date: date | None,
    added_by: uuid.UUID | None = None,
) -> tuple[Entry, Photo]:
    """Make the waiting photo a normal diary photo of one entry, then delete its copy.

    ``added_by`` is the person adding it; a new entry records them (row 100), so it is a
    new draft for everyone else in the diary, and so does the photo, so it is new to
    everyone else on an entry that is already published.

    Exactly one of *entry_id* (an entry of this diary) and *entry_date* (a new manual
    draft entry) is given. The photo row is locked first; the owner's plan decides
    whether the entry has room, and is checked before anything is stored. This commits
    (the objects may only go once the diary photo is saved), and the caller queues the
    location refresh for a new entry afterwards.

    A storage error while deleting the copy is logged, not raised: the row is already
    `added` and keeps its keys, and the 30-day sweep deletes whatever it names.
    """
    if (entry_id is None) == (entry_date is None):
        raise ValueError("add_to_entry needs exactly one of entry_id or entry_date")
    locked = (
        await db.execute(
            select(GuestPhoto)
            .where(GuestPhoto.id == gp.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is None or locked.status != "ready":
        raise HTTPException(status_code=409, detail="not_ready")
    gp = locked
    owner = await db.get(User, diary.owner_user_id)
    assert owner is not None

    if entry_id is not None:
        entry = (
            await db.execute(
                select(Entry).where(
                    Entry.id == entry_id, Entry.diary_id == diary.id, Entry.deleted_at.is_(None)
                )
            )
        ).scalar_one_or_none()
        if entry is None:
            raise HTTPException(status_code=404, detail="not_found")
    else:
        entry = Entry(
            diary_id=diary.id,
            entry_date=entry_date,
            body_source="llm",  # nothing a person wrote yet, as for a blank manual entry
            status="draft",
            created_by="manual",
            created_by_user_id=added_by,
        )
        db.add(entry)
        await db.flush()
    # The plan is the owner's, whoever adds. Before the photo is stored.
    await ensure_photo_room(db, entry.id, owner)

    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(None, load_guest_image, gp, "full")
    except LookupError:
        raise HTTPException(status_code=409, detail="not_ready") from None
    try:
        photo = await ingest_photo(
            db,
            owner=owner,
            data=data,
            source="guest",
            storage_of=owner,
            taken_at_fallback=gp.taken_at,
        )
    except UnsupportedPhoto:
        raise HTTPException(status_code=422, detail="unsupported_photo") from None
    del data
    db.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id, added_by_user_id=added_by))
    gp.status = "added"
    gp.photo_id = photo.id
    gp.added_at = datetime.now(tz=UTC)
    await db.commit()

    try:
        await loop.run_in_executor(None, delete_guest_objects, gp)
    except Exception as exc:  # noqa: BLE001
        # The keys stay on the row, so the 30-day sweep finds the objects.
        log.warning("guest_photo_add_cleanup_failed", error_class=type(exc).__name__)
        return entry, photo
    gp.upload_s3_key = gp.s3_key = gp.thumbnail_s3_key = None
    await db.commit()
    return entry, photo


async def delete_photo(db: AsyncSession, gp: GuestPhoto) -> None:
    """Delete the objects, then the row. A storage error is raised and the row stays,
    so the delete can be tried again. Does not commit."""
    await asyncio.get_running_loop().run_in_executor(None, delete_guest_objects, gp)
    await db.execute(delete(GuestPhoto).where(GuestPhoto.id == gp.id))


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------


async def sweep(db: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    """Housekeeping, run every ten minutes:

    1. Re-queue `processing` rows older than 15 minutes (a lost task, a killed worker),
       unless they have already started MAX_DECODE_ATTEMPTS decodes: a picture that
       keeps killing its worker is marked `failed` and its upload deleted.
    2. Delete every photo older than 30 days, whatever its status: objects first, then
       the row. A storage error leaves that row for the next run.
    3. Delete senders with no photos left that are over 30 days old.

    Commits after each row it changes, so a failure part-way keeps the work done.
    """
    from app.workers.guest_photos import queue_guest_photo

    now = now or datetime.now(tz=UTC)
    loop = asyncio.get_running_loop()
    requeued = expired = 0

    stuck = (
        await db.execute(
            select(GuestPhoto.id, GuestPhoto.attempts).where(
                GuestPhoto.status == "processing", GuestPhoto.created_at < now - STUCK_AFTER
            )
        )
    ).all()
    for gid, attempts in stuck:
        if attempts < MAX_DECODE_ATTEMPTS:
            queue_guest_photo(gid)
            requeued += 1
            continue
        gp = (
            await db.execute(select(GuestPhoto).where(GuestPhoto.id == gid).with_for_update())
        ).scalar_one_or_none()
        if gp is None or gp.status != "processing":
            continue
        try:
            await loop.run_in_executor(None, delete_guest_objects, gp)
        except Exception as exc:  # noqa: BLE001
            log.warning("guest_photo_giveup_cleanup_failed", error_class=type(exc).__name__)
            await db.rollback()
            continue
        gp.upload_s3_key = None
        gp.status = "failed"
        await db.commit()
        log.info("guest_photo_gave_up", guest_photo_id=str(gid), attempts=attempts)

    old = (
        (
            await db.execute(
                select(GuestPhoto.id).where(
                    GuestPhoto.created_at < now - timedelta(days=DELETE_AFTER_DAYS)
                )
            )
        )
        .scalars()
        .all()
    )
    for gid in old:
        gp = (
            await db.execute(select(GuestPhoto).where(GuestPhoto.id == gid).with_for_update())
        ).scalar_one_or_none()
        if gp is None:
            continue
        try:
            await delete_photo(db, gp)
        except Exception as exc:  # noqa: BLE001
            log.warning("guest_photo_expire_failed", error_class=type(exc).__name__)
            await db.rollback()
            continue
        await db.commit()
        expired += 1

    senders = await db.execute(
        delete(GuestPhotoSender)
        .where(
            GuestPhotoSender.created_at < now - timedelta(days=DELETE_AFTER_DAYS),
            ~select(GuestPhoto.id).where(GuestPhoto.sender_id == GuestPhotoSender.id).exists(),
        )
        .returning(GuestPhotoSender.id)
    )
    removed = len(senders.all())
    await db.commit()
    return {"requeued": requeued, "expired": expired, "senders": removed}
