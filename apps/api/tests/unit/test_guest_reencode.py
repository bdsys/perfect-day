"""Guest photos are re-encoded before anyone sees them: metadata stripped, size bounded.

The pictures come from strangers with no account, onto a small shared home server, so
two things matter most (Review Focus 1 and 2): nothing that says where or on what the
photo was taken survives, and a picture built to exhaust memory is refused from its
header, before any pixel is unpacked.
"""

from __future__ import annotations

import struct
import zlib
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pillow_heif
import pytest
from PIL import AvifImagePlugin, Image, ImageFile, JpegImagePlugin, WebPImagePlugin
from pillow_heif import as_plugin, heif

from app.services import guest_photos
from app.services.guest_photos import reencode_guest_photo
from app.services.photo_ingest import UnsupportedPhoto

pillow_heif.register_heif_opener()


def _exif(**tags) -> Image.Exif:
    exif = Image.Exif()
    if "orientation" in tags:
        exif[0x0112] = tags["orientation"]
    if tags.get("camera"):
        exif[0x010F] = "TestMake"  # Make
        exif[0x0110] = "TestModel"  # Model
    if "taken" in tags:
        ifd = exif.get_ifd(0x8769)
        ifd[36867] = tags["taken"]  # DateTimeOriginal
        if "offset" in tags:
            ifd[36881] = tags["offset"]  # OffsetTimeOriginal
    if tags.get("gps"):
        gps = exif.get_ifd(0x8825)
        gps[1], gps[2] = "S", (36.0, 50.0, 0.0)
        gps[3], gps[4] = "E", (174.0, 45.0, 0.0)
    return exif


def _encode(img: Image.Image, fmt: str, **kw) -> bytes:
    buf = BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _open(jpeg: bytes) -> Image.Image:
    out = Image.open(BytesIO(jpeg))
    assert out.format == "JPEG"
    return out


XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
    b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description '
    b'xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="36,50S"/>'
    b"</rdf:RDF></x:xmpmeta>"
)


def test_jpeg_gps_and_camera_stripped_taken_at_kept():
    exif = _exif(camera=True, gps=True, taken="2026:11:28 14:05:00", offset="+13:00")
    data = _encode(
        Image.new("RGB", (64, 48), (200, 30, 30)),
        "JPEG",
        exif=exif.tobytes(),
        icc_profile=b"not-really-a-profile" * 4,
        xmp=XMP,
    )
    # The input really carries what must go.
    src = Image.open(BytesIO(data))
    assert src.getexif().get_ifd(0x8825) and "icc_profile" in src.info and "xmp" in src.info

    jpeg, taken_at = reencode_guest_photo(data)

    out = _open(jpeg)
    assert not out.getexif()
    assert "icc_profile" not in out.info
    assert "xmp" not in out.info
    for leak in (b"TestMake", b"TestModel", b"GPSLatitude", b"not-really-a-profile"):
        assert leak not in jpeg
    assert taken_at == datetime(2026, 11, 28, 14, 5, tzinfo=timezone(timedelta(hours=13)))


def test_heic_with_xmp_and_gps_stripped():
    exif = _exif(camera=True, gps=True)
    data = _encode(Image.new("RGB", (32, 24), (10, 120, 200)), "HEIF", exif=exif.tobytes(), xmp=XMP)
    assert "xmp" in Image.open(BytesIO(data)).info

    jpeg, _ = reencode_guest_photo(data)

    out = _open(jpeg)
    assert not out.getexif()
    assert "xmp" not in out.info
    assert "icc_profile" not in out.info
    assert b"GPSLatitude" not in jpeg and b"TestMake" not in jpeg


def test_rotated_jpeg_is_upright():
    data = _encode(Image.new("RGB", (200, 100)), "JPEG", exif=_exif(orientation=6).tobytes())
    jpeg, taken_at = reencode_guest_photo(data)
    out = _open(jpeg)
    assert out.size == (100, 200)
    assert not out.getexif()  # the orientation went with the rest: it is applied
    assert taken_at is None


def test_long_side_capped_at_4096():
    data = _encode(Image.new("RGB", (6000, 3000), (40, 90, 160)), "JPEG")
    jpeg, _ = reencode_guest_photo(data)
    assert _open(jpeg).size == (4096, 2048)


@pytest.mark.parametrize(
    ("size", "drafted", "out"),
    [
        ((16000, 2000), (8000, 1000), (4096, 512)),  # a panorama: 1/2 still leaves 8000
        ((2000, 16000), (1000, 8000), (512, 4096)),  # the same, upright
        ((8064, 6048), (8064, 6048), (4096, 3072)),  # a 48 MP phone photo: no reduction
    ],
)
def test_wide_jpeg_decodes_at_reduced_scale(monkeypatch, size, drafted, out):
    """The draft box keeps the photo's shape with its long side at 4096, so a panorama
    decodes at the largest power-of-two reduction that still leaves 4096 to shrink from
    (a square 4096 box would need both sides over 4096 and never reduce it)."""
    data = _encode(Image.new("RGB", size, (40, 90, 160)), "JPEG")
    seen: list[tuple[int, int]] = []
    real_load = JpegImagePlugin.JpegImageFile.load

    def spy(self):
        seen.append(self.size)
        return real_load(self)

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "load", spy)
    jpeg, _ = reencode_guest_photo(data)
    assert seen[0] == drafted
    assert _open(jpeg).size == out


def test_png_with_alpha_flattened_white():
    data = _encode(Image.new("RGBA", (16, 16), (0, 0, 0, 0)), "PNG")
    jpeg, _ = reencode_guest_photo(data)
    out = _open(jpeg).convert("RGB")
    assert out.getpixel((0, 0)) == (255, 255, 255)
    assert out.getpixel((8, 8)) == (255, 255, 255)


def _png_header(width: int, height: int) -> bytes:
    """A PNG that claims width x height but carries almost no data: a bomb's header."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 1024))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def no_decode(monkeypatch):
    """Arm it once the test's input exists: from then on any pixel decode fails the test.
    Calls are recorded too, because code that catches every exception (parse_exif does)
    would otherwise hide the failure."""
    calls: list[str] = []

    def guard(name):
        def _load(self, *a, **k):
            calls.append(name)
            raise AssertionError(f"{name} decoded the picture")

        return _load

    def arm() -> list[str]:
        for cls, name in (
            (Image.Image, "Image.load"),
            (ImageFile.ImageFile, "ImageFile.load"),
            (WebPImagePlugin.WebPImageFile, "WebP.load"),
            (AvifImagePlugin.AvifImageFile, "AVIF.load"),
            (as_plugin._LibHeifImageFile, "HEIF.load"),
            (heif.BaseImage, "libheif decode"),
        ):
            monkeypatch.setattr(cls, "load", guard(name))
        return calls

    return arm


def test_png_over_60mp_refused_before_decode(no_decode):
    assert Image.MAX_IMAGE_PIXELS == int(1024 * 1024 * 1024 // 4 // 3)  # Pillow's default
    data = _png_header(8000, 8000)  # 64 MP: under Pillow's own bomb limit, over ours
    calls = no_decode()
    assert Image.open(BytesIO(data)).size == (8000, 8000)
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


def test_png_decompression_bomb_refused(no_decode):
    data = _png_header(30000, 30000)
    calls = no_decode()
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


def _small(fmt: str) -> bytes:
    return _encode(Image.new("RGB", (64, 48), (90, 160, 40)), fmt)


@pytest.mark.parametrize("fmt", ["HEIF", "WEBP", "AVIF"])
def test_heic_webp_avif_size_read_without_decode(fmt, no_decode, monkeypatch):
    """Each format's opener must report the size from the header alone (Review Focus 1).

    The file is real and small; with the cap patched to 100 pixels it is "too big", so
    reaching the check without any decode proves the check runs from the header.
    """
    data = _small(fmt)
    monkeypatch.setattr(guest_photos, "GUEST_MAX_PIXELS_OTHER", 100)
    calls = no_decode()
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


@pytest.mark.parametrize("fmt", ["HEIF", "WEBP", "AVIF", "GIF"])
def test_other_formats_reencode_to_jpeg(fmt):
    """Control for the test above: under the cap, each format does decode and convert."""
    jpeg, _ = reencode_guest_photo(_small(fmt))
    out = _open(jpeg)
    assert out.size == (64, 48)


def _seg(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def _non_interleaved_jpeg(width: int, height: int) -> bytes:
    """A sequential (SOF0, not progressive) JPEG with each of its 3 components in its
    own scan. libjpeg buffers such a file's whole image, exactly as for a progressive
    one, though nothing in Pillow's info says so. Built by splicing the scans of three
    single-component JPEGs (same standard tables) under one 3-component frame."""

    def parts(jpeg: bytes) -> tuple[dict[int, list[bytes]], bytes]:
        found: dict[int, list[bytes]] = {}
        i = 2
        while True:
            marker = jpeg[i + 1]
            length = struct.unpack(">H", jpeg[i + 2 : i + 4])[0]
            found.setdefault(marker, []).append(jpeg[i + 4 : i + 2 + length])
            i += 2 + length
            if marker == 0xDA:
                return found, jpeg[i : jpeg.rindex(b"\xff\xd9")]

    scans = []
    for value in (120, 60, 200):
        found, data = parts(_encode(Image.new("L", (width, height), value), "JPEG"))
        scans.append(data)
    sof = struct.pack(">BHHB", 8, height, width, 3) + b"".join(
        bytes([cid, 0x11, 0]) for cid in (1, 2, 3)
    )
    out = b"\xff\xd8" + _seg(0xDB, found[0xDB][0]) + _seg(0xC0, sof)
    out += b"".join(_seg(0xC4, table) for table in found[0xC4])
    for cid, data in zip((1, 2, 3), scans, strict=True):
        out += _seg(0xDA, bytes([1, cid, 0x00, 0, 63, 0])) + data
    return out + b"\xff\xd9"


@pytest.mark.parametrize(
    ("mode", "size"),
    [
        ("RGB", (6000, 4001)),  # just over 24 MP x 3 bands = 72M samples
        ("CMYK", (5000, 4000)),  # 20 MP x 4 bands = 80M samples
    ],
)
def test_large_progressive_jpeg_refused_before_decode(no_decode, mode, size):
    """A progressive JPEG decodes its whole image's coefficients at full size, whatever
    the draft scale, so the cap on samples is checked from the header."""
    data = _encode(Image.new(mode, size, 90), "JPEG", progressive=True)
    assert Image.open(BytesIO(data)).info.get("progressive")
    calls = no_decode()
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


def test_large_non_interleaved_jpeg_refused_before_decode(no_decode):
    """The same buffering without the progressive flag: the first scan holds fewer
    components than the frame."""
    data = _non_interleaved_jpeg(6000, 4001)
    assert not Image.open(BytesIO(data)).info.get("progressive")
    calls = no_decode()
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


def _rgb_jpeg(size: tuple[int, int], **kw) -> bytes:
    return _encode(Image.new("RGB", size, 90), "JPEG", **kw)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(lambda: _rgb_jpeg((1200, 900), progressive=True), id="small-progressive"),
        pytest.param(lambda: _non_interleaved_jpeg(400, 300), id="small-non-interleaved"),
        pytest.param(lambda: _rgb_jpeg((6000, 4001)), id="large-baseline"),
    ],
)
def test_jpegs_under_the_sample_cap_or_baseline_still_reencode(data):
    jpeg, _ = reencode_guest_photo(data())
    assert max(_open(jpeg).size) <= 4096


def test_not_an_image_refused():
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n")


def test_truncated_jpeg_refused():
    data = _encode(Image.effect_noise((256, 256), 64).convert("RGB"), "JPEG")
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data[: len(data) // 2])


def test_sniffed_type_must_match_the_decoder():
    """A JPEG's opening bytes on a PNG body is not decoded as anything."""
    png = _encode(Image.new("RGB", (8, 8)), "PNG")
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(b"\xff\xd8\xff" + png[3:])


def test_gif_first_frame_only():
    red = Image.new("RGB", (20, 20), (255, 0, 0))
    blue = Image.new("RGB", (20, 20), (0, 0, 255))
    data = _encode(red, "GIF", save_all=True, append_images=[blue], duration=100, loop=0)
    assert Image.open(BytesIO(data)).n_frames == 2

    jpeg, _ = reencode_guest_photo(data)

    out = _open(jpeg)
    assert getattr(out, "n_frames", 1) == 1
    r, g, b = out.convert("RGB").getpixel((10, 10))
    assert r > 200 and g < 60 and b < 60


def _lossless_jpeg(width: int, height: int, sof: int = 0xC3) -> bytes:
    """A lossless JPEG header (SOF3 by default): a 3-component frame and a scan holding
    all three components, so it looks sequential to the multi-scan check. Lossless
    decoding ignores draft()'s scaling: it would always unpack the full picture. No
    phone or camera makes these."""
    plain = _rgb_jpeg((16, 16))
    tables, i = [], 2
    while plain[i + 1] != 0xDA:
        length = struct.unpack(">H", plain[i + 2 : i + 4])[0]
        if plain[i + 1] == 0xC4:
            tables.append(plain[i : i + 2 + length])
        i += 2 + length
    frame = struct.pack(">BHHB", 8, height, width, 3) + b"".join(
        bytes([cid, 0x11, 0]) for cid in (1, 2, 3)
    )
    scan = bytes([3, 1, 0x00, 2, 0x11, 3, 0x11, 1, 0, 0])  # predictor 1, no point transform
    return (
        b"\xff\xd8"
        + _seg(sof, frame)
        + b"".join(tables)
        + _seg(0xDA, scan)
        + b"\x00" * 64
        + b"\xff\xd9"
    )


@pytest.mark.parametrize("sof", [0xC3, 0xC7, 0xCB, 0xCF])
@pytest.mark.parametrize("size", [(64, 48), (8000, 6000)])
def test_lossless_jpeg_refused_before_decode(no_decode, sof, size):
    data = _lossless_jpeg(*size, sof=sof)
    assert Image.open(BytesIO(data)).size == size  # Pillow opens it as a JPEG
    calls = no_decode()
    with pytest.raises(UnsupportedPhoto):
        reencode_guest_photo(data)
    assert calls == []


def test_mpo_second_image_and_metadata_dropped():
    """An MPO (a phone's multi-picture JPEG) whose second picture carries its own camera
    and GPS, plus XMP and an ICC profile, comes out as one JPEG with none of it (M8a)."""
    first_exif = Image.Exif()
    first_exif[0x010F] = "FirstCam"  # Make
    first_exif[0x8825] = {1: "N", 2: (37.0, 46.0, 29.64)}  # GPS
    second_exif = Image.Exif()
    second_exif[0x010F] = "SecondCam"
    second_exif[0x8825] = {1: "S", 2: (36.0, 50.0, 0.0)}
    first = Image.new("RGB", (300, 200), (200, 10, 10))
    second = Image.new("RGB", (300, 200), (10, 200, 10))
    second.encoderinfo = {"exif": second_exif.tobytes()}  # Pillow saves it with frame 2
    data = _encode(
        first,
        "MPO",
        save_all=True,
        append_images=[second],
        exif=first_exif.tobytes(),
        xmp=b'<x:xmpmeta xmlns:x="adobe:ns:meta/">SECRETXMP</x:xmpmeta>',
        icc_profile=b"\0" * 200 + b"SECRETICC",
    )
    for needle in (b"FirstCam", b"SecondCam", b"SECRETXMP", b"SECRETICC", b"MPF"):
        assert needle in data, needle  # the fixture really carries each
    src = Image.open(BytesIO(data))
    assert src.format == "MPO" and src.n_frames == 2
    src.seek(1)
    assert src.getexif().get(0x010F) == "SecondCam"

    jpeg, _ = reencode_guest_photo(data)

    assert jpeg.count(b"\xff\xd8") == 1  # one picture
    for needle in (b"FirstCam", b"SecondCam", b"SECRETXMP", b"SECRETICC", b"MPF", b"Exif"):
        assert needle not in jpeg, needle
    out = _open(jpeg)
    assert getattr(out, "n_frames", 1) == 1
    assert dict(out.getexif()) == {}
    assert not {"icc_profile", "xmp", "exif", "mp", "mpinfo"} & set(out.info)
    r, g, b = out.getpixel((150, 100))
    assert r > 150 and g < 60  # the first picture's red, not the second's green
