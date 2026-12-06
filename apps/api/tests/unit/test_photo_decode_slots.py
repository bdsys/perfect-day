"""At most DECODE_SLOTS full image decodes at once in one process (row 52's leftover).

A JPEG up to Pillow's bomb limit (about 179 MP, roughly 0.5 GB decoded) is allowed, and
strip_location decodes it in full each time a family member views it. On the shared
8 GB NUC, several at once could run the box out of memory; extra decodes wait instead.
"""

from __future__ import annotations

import threading
import time
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from app.services import photos


def _jpeg() -> bytes:
    out = BytesIO()
    Image.new("RGB", (64, 48), (200, 100, 50)).save(out, "JPEG")
    return out.getvalue()


def _png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (64, 48), (10, 100, 50)).save(out, "PNG")
    return out.getvalue()


def test_decode_slots_default_is_two():
    assert photos.DECODE_SLOTS == 2


def test_no_more_than_the_slots_decode_at_once():
    real_open = Image.open
    lock = threading.Lock()
    state = {"now": 0, "most": 0}

    def slow_open(*args, **kwargs):
        with lock:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        time.sleep(0.05)
        try:
            return real_open(*args, **kwargs)
        finally:
            with lock:
                state["now"] -= 1

    jpeg, png = _jpeg(), _png()
    jobs = [
        lambda: photos.strip_location(jpeg, "image/jpeg"),
        lambda: photos.strip_location(png, "image/png"),
        lambda: photos.generate_thumbnail(jpeg, "image/jpeg"),
        lambda: photos.generate_thumbnail(png, "image/png"),
        lambda: photos.strip_location(jpeg, "image/jpeg"),
        lambda: photos.generate_thumbnail(jpeg, "image/jpeg"),
    ]
    # too_many_pixels opens the header too; only the decoding functions are measured here.
    with patch.object(photos, "_refuse_huge", lambda data: None), patch(
        "PIL.Image.open", slow_open
    ):
        threads = [threading.Thread(target=job) for job in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
    assert state["most"] <= photos.DECODE_SLOTS
    assert state["most"] >= 1


def test_a_failed_decode_gives_its_slot_back():
    for _ in range(photos.DECODE_SLOTS + 2):
        try:
            photos.strip_location(b"not an image", "image/jpeg")
        except ValueError:
            pass
    # All slots free again: this would block for ever if one leaked.
    done = threading.Event()

    def take_all():
        for _ in range(photos.DECODE_SLOTS):
            photos._decode_slots.acquire()
        for _ in range(photos.DECODE_SLOTS):
            photos._decode_slots.release()
        done.set()

    threading.Thread(target=take_all, daemon=True).start()
    assert done.wait(2)
