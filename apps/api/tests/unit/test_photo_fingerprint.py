"""The fingerprint an uploaded photo is recognised by: keyed, per account, and kept inside."""

from __future__ import annotations

import hashlib
import hmac
import uuid

from app.core import photo_crypto
from app.core.photo_crypto import derive_kek, photo_fingerprint
from app.routers.v1.photos import AttachedPhotoOut, PhotoOut, UploadedPhotoOut

ONE, TWO = uuid.UUID(int=1), uuid.UUID(int=2)
PICTURE = b"\xff\xd8\xff the same picture"


def test_the_same_file_has_one_fingerprint_and_one_byte_makes_another():
    assert photo_fingerprint(ONE, PICTURE) == photo_fingerprint(ONE, bytes(PICTURE))
    assert len(photo_fingerprint(ONE, PICTURE)) == 32
    assert photo_fingerprint(ONE, PICTURE) != photo_fingerprint(ONE, PICTURE + b"\0")


def test_two_accounts_with_the_same_picture_cannot_be_matched():
    assert photo_fingerprint(ONE, PICTURE) != photo_fingerprint(TWO, PICTURE)


def test_it_is_no_plain_hash_and_needs_the_servers_secret(monkeypatch):
    real = photo_fingerprint(ONE, PICTURE)
    guesses = [
        hashlib.sha256(PICTURE).digest(),
        hashlib.sha256(ONE.bytes + PICTURE).digest(),
        hmac.digest(ONE.bytes, PICTURE, "sha256"),
        # Nor is it made with the key that protects the account's photos.
        hmac.digest(derive_kek(ONE), PICTURE, "sha256"),
    ]
    assert real not in guesses
    monkeypatch.setattr(photo_crypto, "_get_master_secret", lambda: b"\x07" * 32)
    assert photo_fingerprint(ONE, PICTURE) != real


def test_no_answer_about_a_photo_has_a_field_for_it():
    for answer in (PhotoOut, UploadedPhotoOut, AttachedPhotoOut):
        assert not [name for name in answer.model_fields if "finger" in name or "hash" in name]
