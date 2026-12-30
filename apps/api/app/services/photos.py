"""Sync helpers for photo upload/encryption/thumbnailing.

No DB or SQLAlchemy access here. boto3 is sync, so all S3 ops are sync calls
that callers may run via run_in_executor when needed.
"""
from __future__ import annotations

import dataclasses
import datetime
import math
import re
import threading
from io import BytesIO
from typing import Any

ALLOWED_MIME: frozenset[str] = frozenset({
    "image/jpeg",
    "image/png",
    "image/heic",
    "image/heif",
    "image/webp",
    "image/gif",
    "image/avif",
})

MAX_BYTES: int = 50 * 1024 * 1024
# A small file can decode to a huge image (tracker row 52): a PNG of one colour, a few
# kilobytes, can be 100 MP, and these helpers decode at full size. Non-JPEGs above this are
# refused from the header, before anything decodes (see too_many_pixels). Above a 48 MP
# phone photo (8064 x 6048), and the same number guest uploads use for non-JPEGs
# (guest_photos.GUEST_MAX_PIXELS_OTHER).
MAX_PIXELS: int = 60_000_000

# At most this many full image decodes at once in one process (row 52's leftover). A
# JPEG up to Pillow's bomb limit (about 179 MP, roughly 0.5 GB decoded) is allowed, and
# strip_location decodes it in full each time a family member views it; on the shared
# 8 GB NUC a few at once could run the box out of memory. Extra decodes wait.
DECODE_SLOTS: int = 2
_decode_slots = threading.BoundedSemaphore(DECODE_SLOTS)
THUMBNAIL_LONGEST_EDGE: int = 512
THUMBNAIL_QUALITY: int = 80


def detect_mime(head: bytes) -> str | None:
    """Sniff image MIME from the first ~32 bytes. Returns None on unknown."""
    if not head:
        return None
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"hevx"):
            return "image/heic"
        if brand == b"heif":
            return "image/heif"
        if brand in (b"avif", b"avis"):
            return "image/avif"
    return None



def _exif_dms_to_decimal(dms, ref: str) -> float | None:
    """Convert EXIF DMS to decimal degrees.

    Handles both Pillow's flat float tuple (deg, min, sec) returned by
    get_ifd(), and raw rational tuples ((num, denom), ...) from other sources.
    """
    try:
        def _to_float(v) -> float:
            if isinstance(v, tuple):
                return v[0] / v[1]
            return float(v)

        deg = _to_float(dms[0])
        minutes = _to_float(dms[1])
        seconds = _to_float(dms[2])
        val = deg + minutes / 60 + seconds / 3600
        if ref in ("S", "W"):
            val = -val
        if math.isnan(val) or math.isinf(val):
            return None
        if ref in ("N", "S") and not (-90 <= val <= 90):
            return None
        if ref in ("E", "W") and not (-180 <= val <= 180):
            return None
        return val
    except (ZeroDivisionError, IndexError, TypeError, ValueError):
        return None


def too_many_pixels(data: bytes) -> bool:
    """True when the image is too big to decode safely, from its header only.

    Any format past Pillow's own bomb limit (Image.open raises DecompressionBombError
    above 2 x MAX_IMAGE_PIXELS, about 179 MP). Below that, non-JPEGs over MAX_PIXELS: a
    JPEG decodes at a reduced scale where it matters (thumbnails), and a 108 MP phone photo
    must still upload, as guest uploads already allow (guest_photos.py).
    Bytes that are not a readable image answer False: refusing those is the decoders' job.
    """
    try:
        import pillow_heif  # type: ignore[import-untyped]
        from PIL import Image

        pillow_heif.register_heif_opener()
        try:
            with Image.open(BytesIO(data)) as img:
                width, height = img.size
                fmt = img.format
        except Image.DecompressionBombError:
            return True
    except Exception:
        return False
    return fmt not in ("JPEG", "MPO") and width * height > MAX_PIXELS


def _refuse_huge(data: bytes) -> None:
    if too_many_pixels(data):
        raise ValueError("too_many_pixels")


@dataclasses.dataclass(frozen=True)
class _Exif:
    """What a file says about when and where, as written in it."""

    taken: Any = None  # DateTimeOriginal, else DateTime
    original_offset: Any = None  # OffsetTimeOriginal
    offset: Any = None  # the one that belongs to `taken`
    gps_time: datetime.datetime | None = None  # UTC, with no tzinfo
    lat: float | None = None
    lon: float | None = None


def _read_exif(image_bytes: bytes) -> _Exif:
    """Any error → nothing."""
    if too_many_pixels(image_bytes):
        return _Exif()  # a PNG's EXIF can sit after its pixels: reading it would decode them
    try:
        from PIL import ExifTags, Image

        img = Image.open(BytesIO(image_bytes))
        exif = img.getexif()
        if not exif:
            return _Exif()

        ifd = exif.get_ifd(ExifTags.IFD.Exif) if hasattr(ExifTags, "IFD") else exif
        original = ifd.get(36867)
        original_offset = ifd.get(36881)
        offset = original_offset if original else ifd.get(36880) or original_offset

        lat = lon = gps_time = None
        gps_ifd = None
        if hasattr(ExifTags, "IFD"):
            try:
                gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            except (KeyError, AttributeError):
                gps_ifd = None
        if gps_ifd:
            lat_dms, lat_ref = gps_ifd.get(2), gps_ifd.get(1)
            lon_dms, lon_ref = gps_ifd.get(4), gps_ifd.get(3)
            if lat_dms and lat_ref:
                lat = _exif_dms_to_decimal(lat_dms, lat_ref)
            if lon_dms and lon_ref:
                lon = _exif_dms_to_decimal(lon_dms, lon_ref)
            gps_time = _gps_time(gps_ifd)
        return _Exif(original or exif.get(306), original_offset, offset, gps_time, lat, lon)
    except Exception:
        return _Exif()


def _gps_time(gps_ifd) -> datetime.datetime | None:
    """GPSDateStamp and GPSTimeStamp together: UTC, with no tzinfo. None without both, or
    when the camera says it had no fix (GPSStatus V)."""
    try:
        if gps_ifd.get(9) == "V":
            return None
        day = datetime.datetime.strptime(gps_ifd.get(29), "%Y:%m:%d")
        h, m, s = (v[0] / v[1] if isinstance(v, tuple) else float(v) for v in gps_ifd.get(7))
        if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 61):
            return None
        return day + datetime.timedelta(hours=h, minutes=m, seconds=s)
    except Exception:  # nothing odd in here may cost the photo its other facts
        return None


def _written_zone(offset: Any) -> datetime.timezone | None:
    """The zone in an EXIF offset ("+02:00", "Z"). Cameras that don't know theirs leave it
    out, or blank ("   :  ")."""
    if not isinstance(offset, str):
        return None
    if offset.strip() == "Z":
        return datetime.UTC
    found = re.fullmatch(r"([+-])(\d\d):?([0-5]\d)", offset.strip())
    if found is None or int(found[2]) > 14:
        return None
    ahead = datetime.timedelta(hours=int(found[2]), minutes=int(found[3]))
    return datetime.timezone(-ahead if found[1] == "-" else ahead)


# How far the camera's clock may be from the GPS time for the two to tell its zone.
_GPS_TOLERANCE = 120  # seconds


def _zone_from_gps(
    local: datetime.datetime, gps_time: datetime.datetime | None
) -> datetime.timezone | None:
    """The zone the camera's clock was in, from the GPS time beside it. Zones are whole
    quarter hours from UTC, -12 to +14 hours: anything else is an old fix or a wrong clock."""
    if gps_time is None:
        return None
    ahead = (local - gps_time).total_seconds()
    quarters = round(ahead / 900)
    if abs(ahead - quarters * 900) > _GPS_TOLERANCE or not -12 * 4 <= quarters <= 14 * 4:
        return None
    return datetime.timezone(datetime.timedelta(minutes=15 * quarters))


def _taken_at(exif: _Exif, zone: datetime.tzinfo | None) -> datetime.datetime | None:
    if not isinstance(exif.taken, str):
        return None
    try:
        local = datetime.datetime.strptime(exif.taken, "%Y:%m:%d %H:%M:%S")
        its_zone = (
            _written_zone(exif.offset)
            or _zone_from_gps(local, exif.gps_time)
            or zone
            or datetime.UTC
        )
        # When the clocks go back an hour comes twice: this takes the first. An hour skipped
        # when they go forward is read as if they hadn't yet.
        return local.replace(tzinfo=its_zone).astimezone(datetime.UTC)
    except (ValueError, OverflowError):
        return None


def parse_exif(image_bytes: bytes, zone: datetime.tzinfo | None = None) -> dict:
    """When (UTC) and where a photo was taken, from its EXIF. Any error → all None.

    Many cameras write their local time and not its zone. The file's own offset is used, else
    the zone its GPS time shows, else *zone*: the diary's or the person's
    (photo_ingest.photo_zone). With none of them the time is read as UTC.
    """
    exif = _read_exif(image_bytes)
    return {"taken_at": _taken_at(exif, zone), "lat": exif.lat, "lon": exif.lon}


def _time_in_fingerprint(exif: _Exif) -> datetime.datetime | None:
    """The time as it was read before zones were guessed. Fingerprints in the database were
    made with it, so it must never change, and never depend on whose photo it is."""
    if not exif.taken:
        return None
    try:
        local = datetime.datetime.strptime(exif.taken, "%Y:%m:%d %H:%M:%S")
        offset = exif.original_offset
        if offset and len(offset) >= 6:
            sign = 1 if offset[0] == "+" else -1
            ahead = datetime.timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6]))
            return local.replace(tzinfo=datetime.timezone(sign * ahead))
        return local.replace(tzinfo=datetime.UTC)
    except (ValueError, TypeError):
        return None


# Register HEIF opener at module load.
try:
    import pillow_heif  # type: ignore[import-untyped]
    pillow_heif.register_heif_opener()
except ImportError:
    pass


# JPEG segments that only describe the picture: EXIF and XMP, IPTC, comments.
_DESCRIBING_SEGMENTS = {0xE1, 0xED, 0xFE}


def what_makes_a_photo(data: bytes) -> bytes:
    """The part of a file that has to be equal for two files to be the same photo.

    For a JPEG: the picture, which way up it is, and the time and place we read from it. The
    rest of what describes it is left out, because an iPhone writes a new code into the camera
    maker's note each time a photo is picked in a browser. Any other file, or a JPEG that
    can't be taken apart, counts whole.
    """
    if data[:3] != b"\xff\xd8\xff":
        return data
    picture: list[bytes] = []
    at = 2
    while True:
        if at + 4 > len(data) or data[at] != 0xFF:
            return data
        marker = data[at + 1]
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        if marker == 0xFF or length < 2 or at + 2 + length > len(data):
            return data
        if marker == 0xDA:  # the picture itself, to the end of the file
            picture.append(data[at:])
            break
        if marker not in _DESCRIBING_SEGMENTS:
            picture.append(data[at : at + 2 + length])
        at += 2 + length
    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as img:
            way_up = img.getexif().get(274, 1)
    except Exception:
        return data
    exif = _read_exif(data)
    used = f"{way_up}|{_time_in_fingerprint(exif)}|{exif.lat}|{exif.lon}|"
    return used.encode() + b"".join(picture)


def strip_location(data: bytes, mime: str) -> bytes:
    """Return the image with its location and device metadata removed.

    JPEG (and multi-picture MPO, saved as plain JPEG): re-saved at the original quality
    with the EXIF reduced to Orientation only.
    Other types: turned the right way up (the note saying "turn me" goes with the rest),
    then re-saved in the same format without metadata.
    Raises ValueError if the bytes are not a readable image.
    """
    from PIL import Image, ImageOps, JpegImagePlugin

    _refuse_huge(data)
    try:
        with _decode_slots, Image.open(BytesIO(data)) as img:
            img.load()
            fmt = img.format or "JPEG"
            # A colour profile carries no location: keep it so wide-gamut photos stay vivid.
            icc = img.info.get("icc_profile")
            icc_kw = {"icc_profile": icc} if icc else {}
            # A caption some programs write into the file itself; savers copy it too.
            img.info.pop("comment", None)
            out = BytesIO()
            if fmt in ("JPEG", "MPO"):
                # Keep only Orientation. Make, MakerNote, GPS and the IFD1 thumbnail can
                # identify a device or carry a location, so a fresh Exif drops them all.
                orientation = img.getexif().get(0x0112)
                kept = Image.Exif()
                if orientation is not None:
                    kept[0x0112] = orientation
                exif_kw = {"exif": kept.tobytes()} if len(kept) else {}
                img.info.pop("exif", None)
                img.info.pop("xmp", None)
                img.info.pop("XML:com.adobe.xmp", None)
                img.info.pop("mpinfo", None)
                if fmt == "MPO":
                    # A multi-picture JPEG (e.g. a gain-map secondary image) is saved as a
                    # plain JPEG of its first frame; "keep" only works on a real JPEG.
                    img.save(
                        out, "JPEG", qtables=img.quantization,  # type: ignore[attr-defined]
                        subsampling=JpegImagePlugin.get_sampling(img), **exif_kw, **icc_kw,
                    )
                else:
                    img.save(out, "JPEG", quality="keep", **exif_kw, **icc_kw)
            else:
                # Savers (pillow-heif, PNG, WebP) copy metadata out of img.info;
                # clear everything that can carry a location.
                # The profile is handed back explicitly below.
                upright = ImageOps.exif_transpose(img) or img
                for k in ("exif", "xmp", "XML:com.adobe.xmp", "icc_profile"):
                    upright.info.pop(k, None)
                upright.save(out, fmt, **icc_kw)
            return out.getvalue()
    except Exception as exc:
        raise ValueError("unreadable_image") from exc


def generate_thumbnail(image_bytes: bytes, mime: str) -> bytes:
    """Decode → EXIF-rotate → resize ≤512 px longest edge → JPEG q=80.

    Raises ValueError on undecodable input.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    _refuse_huge(image_bytes)
    try:
        with _decode_slots:
            img: Image.Image = Image.open(BytesIO(image_bytes))
            # A JPEG decodes at a reduced scale (still at least 2x the thumbnail), so a big
            # phone photo never decodes at full size here.
            img.draft("RGB", (2 * THUMBNAIL_LONGEST_EDGE, 2 * THUMBNAIL_LONGEST_EDGE))
            img = ImageOps.exif_transpose(img) or img
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail(
                (THUMBNAIL_LONGEST_EDGE, THUMBNAIL_LONGEST_EDGE),
                Image.Resampling.LANCZOS,
            )
            out = BytesIO()
            img.save(out, format="JPEG", quality=THUMBNAIL_QUALITY, optimize=True, comment=b"")
            return out.getvalue()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(f"undecodable image: {e}") from e


SCREEN_LONGEST_EDGE: int = 1280
SCREEN_QUALITY: int = 80


def make_screen_jpeg(data: bytes) -> bytes:
    """A phone-sized copy for the Feed (row 121): upright, at most 1280 px on its longest
    edge, never enlarged, with no metadata but the colour profile, so it is safe to show to
    anyone who may see the photo. Made on each view: nothing new is stored.

    Raises ValueError if the bytes are not a readable image.
    """
    from PIL import Image, ImageOps

    _refuse_huge(data)
    try:
        with _decode_slots, Image.open(BytesIO(data)) as img:
            # A JPEG decodes at a reduced scale (never below this size), so a 12 MP phone
            # photo costs the NUC a fraction of a full decode.
            img.draft("RGB", (SCREEN_LONGEST_EDGE, SCREEN_LONGEST_EDGE))
            icc = img.info.get("icc_profile")  # colour only: no location in it
            upright = ImageOps.exif_transpose(img) or img
            rgb = upright if upright.mode == "RGB" else upright.convert("RGB")
            rgb.thumbnail((SCREEN_LONGEST_EDGE, SCREEN_LONGEST_EDGE), Image.Resampling.LANCZOS)
            out = BytesIO()
            # Pillow copies a file's own caption ("comment") unless it is given another.
            rgb.save(
                out, "JPEG", quality=SCREEN_QUALITY, icc_profile=icc, exif=b"", comment=b""
            )
            return out.getvalue()
    except Exception as e:
        raise ValueError("unreadable_image") from e


# The stored copy of a HEIC photo. No storage limit counts it (app/services/storage.py), so it
# is kept well under the size of the photo: at full size it was as large again, or more.
DISPLAY_LONGEST_EDGE: int = 2560
DISPLAY_QUALITY: int = 80
SAVE_QUALITY: int = 90
_NEEDS_DISPLAY_COPY = frozenset({"image/heic", "image/heif"})


def make_display_jpeg(data: bytes, mime: str) -> bytes | None:
    """A JPEG of a HEIC/HEIF photo to look at, for browsers that cannot show HEIC: at most
    DISPLAY_LONGEST_EDGE px on its longest edge. The original stays as it is.

    Returns None for types browsers already display. The JPEG is built without
    any EXIF (only the colour profile is kept), so it carries no location and is
    safe to show to anyone.
    Raises ValueError on undecodable input.
    """
    return _heic_as_jpeg(data, mime, DISPLAY_QUALITY, DISPLAY_LONGEST_EDGE)


def _heic_as_jpeg(data: bytes, mime: str, quality: int, longest_edge: int | None) -> bytes | None:
    if mime not in _NEEDS_DISPLAY_COPY:
        return None
    _refuse_huge(data)
    from PIL import Image, ImageOps

    try:
        with _decode_slots, Image.open(BytesIO(data)) as img:
            img.load()
            icc = img.info.get("icc_profile")  # colour only: no location in it
            upright = ImageOps.exif_transpose(img) or img
            rgb = upright if upright.mode == "RGB" else upright.convert("RGB")
            if longest_edge is not None:
                rgb.thumbnail((longest_edge, longest_edge), Image.Resampling.LANCZOS)
            out = BytesIO()
            rgb.save(out, format="JPEG", quality=quality, icc_profile=icc, comment=b"")
            return out.getvalue()
    except Exception as e:
        raise ValueError("unreadable_image") from e


def make_save_copy(data: bytes, mime: str) -> tuple[bytes, str]:
    """The file a person saves to their own device, and its type: full size, with no
    location, camera or time. HEIC becomes a JPEG, which every device opens; other types
    stay what they are. Made on each save: nothing new is stored.

    Raises ValueError if the bytes are not a readable image.
    """
    jpeg = _heic_as_jpeg(data, mime, SAVE_QUALITY, None)
    if jpeg is not None:
        return jpeg, "image/jpeg"
    return strip_location(data, mime), mime


# ---------------------------------------------------------------------------
# S3 wrappers
# ---------------------------------------------------------------------------


def _bucket() -> str:
    from app.core.config import get_settings
    return get_settings().s3_bucket_photos


def put_object_bytes(
    key: str, body: bytes | bytearray, content_type: str = "application/octet-stream"
) -> None:
    from app.core.dependencies import get_s3
    get_s3().put_object(Bucket=_bucket(), Key=key, Body=body, ContentType=content_type)


def get_object_bytes(key: str) -> bytes:
    from app.core.dependencies import get_s3
    return get_s3().get_object(Bucket=_bucket(), Key=key)["Body"].read()


def head_object_size(key: str) -> int | None:
    from botocore.exceptions import ClientError

    from app.core.dependencies import get_s3
    try:
        resp = get_s3().head_object(Bucket=_bucket(), Key=key)
        return int(resp["ContentLength"])
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def delete_object(key: str) -> None:
    from botocore.exceptions import ClientError

    from app.core.dependencies import get_s3
    try:
        get_s3().delete_object(Bucket=_bucket(), Key=key)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return
        raise


def stream_object(key: str):
    """Return botocore StreamingBody for *key*. Caller is responsible for closing."""
    from app.core.dependencies import get_s3
    return get_s3().get_object(Bucket=_bucket(), Key=key)["Body"]


def read_object(key: str, dek: bytes, purpose: bytes) -> bytes:
    """One stored photo object, decrypted whole. Blocking: run it in an executor."""
    s3_body = stream_object(key)

    def exact_read(n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = s3_body.read(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    from app.core.photo_crypto import iter_decrypt_stream

    return b"".join(iter_decrypt_stream(exact_read, dek, purpose))
