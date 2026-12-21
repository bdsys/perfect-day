from __future__ import annotations

import hashlib
import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.config import get_settings

_ph = PasswordHasher()


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------


def hash_password(plain: str) -> str:
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, plain)
    except VerifyMismatchError:
        return False


def needs_rehash(hashed: str) -> bool:
    return _ph.check_needs_rehash(hashed)


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------


def create_access_token(
    user_id: uuid.UUID, is_admin: bool = False, session_version: int | None = None
) -> str:
    """An access token. Pass the user's `session_version`: a token without one counts as
    version 0, as tokens issued before versions existed do (`app.core.auth`)."""
    settings = get_settings()
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        "type": "access",
        "admin": is_admin,
    }
    if session_version is not None:
        payload["sv"] = session_version
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


# Any reason a token can't be trusted: bad signature, wrong algorithm, expired, malformed.
InvalidToken = jwt.InvalidTokenError


def decode_access_token(token: str) -> dict:
    """The token's claims; raises InvalidToken. Only the configured algorithm (HS256) is
    accepted, and a token must carry "exp" and "sub"."""
    settings = get_settings()
    return jwt.decode(
        token,
        settings.secret_key,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["exp", "sub"]},
    )


# ---------------------------------------------------------------------------
# Refresh tokens
# ---------------------------------------------------------------------------


def generate_refresh_token() -> tuple[str, str]:
    """Return (raw_token, token_hash)."""
    raw = secrets.token_urlsafe(48)
    h = hashlib.sha256(raw.encode()).hexdigest()
    return raw, h


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------------------------------------------------------------------------
# OAuth token encryption (AES-256-GCM)
# ---------------------------------------------------------------------------


def _get_oauth_key() -> bytes:
    return bytes.fromhex(get_settings().oauth_token_secret)


def encrypt_oauth_token(plaintext: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _get_oauth_key()
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode(), None)
    # Store as: nonce (12 bytes) || ciphertext+tag
    return nonce + ct


def decrypt_oauth_token(ciphertext: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _get_oauth_key()
    nonce, ct = ciphertext[:12], ciphertext[12:]
    return AESGCM(key).decrypt(nonce, ct, None).decode()


def encrypt_secret(plain: str) -> bytes:
    """Encrypt a short secret (e.g. a public link token) with the AES-GCM key."""
    return encrypt_oauth_token(plain)


def decrypt_secret(blob: bytes) -> str:
    return decrypt_oauth_token(blob)
