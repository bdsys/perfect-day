"""Unit tests: password hashing, JWT, refresh token, AES-256-GCM OAuth token encryption."""

from __future__ import annotations

import uuid

import pytest

# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------


class TestPasswordHashing:
    def test_hash_and_verify(self):
        from app.core.security import hash_password, verify_password

        hashed = hash_password("correct-horse-battery-staple")
        assert verify_password("correct-horse-battery-staple", hashed) is True

    def test_wrong_password_rejected(self):
        from app.core.security import hash_password, verify_password

        hashed = hash_password("correct")
        assert verify_password("wrong", hashed) is False

    def test_empty_password_hashes(self):
        from app.core.security import hash_password, verify_password

        hashed = hash_password("")
        assert verify_password("", hashed) is True

    def test_hashes_are_unique(self):
        from app.core.security import hash_password

        h1 = hash_password("same")
        h2 = hash_password("same")
        assert h1 != h2  # argon2 includes salt

    def test_needs_rehash_returns_bool(self):
        from app.core.security import hash_password, needs_rehash

        hashed = hash_password("pw")
        assert isinstance(needs_rehash(hashed), bool)


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------


class TestJWT:
    def test_roundtrip(self):
        from app.core.security import create_access_token, decode_access_token

        uid = uuid.uuid4()
        token = create_access_token(uid)
        payload = decode_access_token(token)
        assert payload["sub"] == str(uid)
        assert payload["type"] == "access"

    def test_admin_flag(self):
        from app.core.security import create_access_token, decode_access_token

        uid = uuid.uuid4()
        token = create_access_token(uid, is_admin=True)
        payload = decode_access_token(token)
        assert payload["admin"] is True

    def test_tampered_token_rejected(self):
        from app.core.security import InvalidToken, create_access_token, decode_access_token

        uid = uuid.uuid4()
        token = create_access_token(uid)
        tampered = token[:-4] + "xxxx"
        with pytest.raises(InvalidToken):
            decode_access_token(tampered)

    def test_wrong_key_rejected(self, monkeypatch):
        from app.core import config
        from app.core.security import create_access_token

        uid = uuid.uuid4()
        token = create_access_token(uid)

        # Patch settings to use a different key for decoding
        monkeypatch.setenv("SECRET_KEY", "a-completely-different-key-of-40-bytes!!")
        config.get_settings.cache_clear()

        from app.core.security import InvalidToken, decode_access_token

        with pytest.raises(InvalidToken):
            decode_access_token(token)

    # Tokens minted on 2026-12-06 by python-jose 3.5.0 with the test secret. PyJWT replaced it
    # (python-jose has PYSEC-2026-4298 and pulls in ecdsa with PYSEC-2026-1325, neither fixed);
    # a token signed before the switch must still work, so nobody is signed out by a deploy.
    JOSE_HS256 = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiI3YjBjMWYwZS0zYTUyLTRkOGUtOWE0My0wZjFkMmMzYjRh"
        "NTkiLCJpYXQiOjE3OTY1MTUyMDAsImV4cCI6NDA3MDkwODgwMCwidHlwZSI6ImFjY2VzcyIsImFkbWluIjpmYWxzZX0."
        "1yr5P_1A5sgXuXlcnxOeomsDPHeJO-PWPgMYaHMCPhY"
    )
    JOSE_HS512 = (
        "eyJhbGciOiJIUzUxMiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiI3YjBjMWYwZS0zYTUyLTRkOGUtOWE0My0wZjFkMmMzYjRh"
        "NTkiLCJpYXQiOjE3OTY1MTUyMDAsImV4cCI6NDA3MDkwODgwMCwidHlwZSI6ImFjY2VzcyIsImFkbWluIjpmYWxzZX0."
        "QvBbTcRA61aVy7Ar42dzUas4XuYYv_LzikufrBzIOxmcMBuoNCTf_3UoZ4qgRpfCVt1tkmvjc6tSaPak89wf7g"
    )

    @pytest.fixture
    def jose_secret(self, monkeypatch):
        """The secret the pinned tokens were signed with (CI sets its own SECRET_KEY)."""
        from app.core import config

        monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only")
        config.get_settings.cache_clear()

    def test_token_signed_before_the_switch_still_works(self, jose_secret):
        from app.core.security import decode_access_token

        payload = decode_access_token(self.JOSE_HS256)
        assert payload["sub"] == "7b0c1f0e-3a52-4d8e-9a43-0f1d2c3b4a59"
        assert payload["type"] == "access"
        assert payload["admin"] is False

    def test_only_hs256_is_accepted(self, jose_secret):
        """The same secret with another algorithm, and an unsigned token, are both refused."""
        import base64
        import json

        from app.core.security import InvalidToken, decode_access_token

        with pytest.raises(InvalidToken):
            decode_access_token(self.JOSE_HS512)
        header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=")
        body = self.JOSE_HS256.split(".")[1].encode()
        with pytest.raises(InvalidToken):
            decode_access_token(f"{header.decode()}.{body.decode()}.")

    def test_expired_token_rejected(self, monkeypatch):
        from app.core import config
        from app.core.security import InvalidToken, create_access_token, decode_access_token

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "-1")
        config.get_settings.cache_clear()
        token = create_access_token(uuid.uuid4())
        with pytest.raises(InvalidToken):
            decode_access_token(token)

    def test_python_jose_is_gone(self):
        """No code imports python-jose, and it is not installed (it has unfixed advisories)."""
        import importlib.util
        import pathlib

        assert importlib.util.find_spec("jose") is None
        assert importlib.util.find_spec("ecdsa") is None
        app_dir = pathlib.Path(__file__).resolve().parents[2] / "app"
        for path in app_dir.rglob("*.py"):
            assert "from jose" not in path.read_text(), path


# ---------------------------------------------------------------------------
# Refresh token
# ---------------------------------------------------------------------------


class TestRefreshToken:
    def test_generate_returns_tuple(self):
        from app.core.security import generate_refresh_token

        raw, hashed = generate_refresh_token()
        assert isinstance(raw, str)
        assert isinstance(hashed, str)
        assert len(raw) > 30

    def test_hash_is_deterministic(self):
        from app.core.security import hash_token

        assert hash_token("abc") == hash_token("abc")

    def test_raw_and_hash_differ(self):
        from app.core.security import generate_refresh_token

        raw, hashed = generate_refresh_token()
        assert raw != hashed

    def test_different_raws_produce_different_hashes(self):
        from app.core.security import generate_refresh_token

        _, h1 = generate_refresh_token()
        _, h2 = generate_refresh_token()
        assert h1 != h2


# ---------------------------------------------------------------------------
# AES-256-GCM OAuth token encryption
# ---------------------------------------------------------------------------


class TestAESGCM:
    def test_encrypt_decrypt_roundtrip(self):
        from app.core.security import decrypt_oauth_token, encrypt_oauth_token

        plain = "ya29.some-google-access-token"
        ct = encrypt_oauth_token(plain)
        assert decrypt_oauth_token(ct) == plain

    def test_each_encrypt_produces_unique_ciphertext(self):
        from app.core.security import encrypt_oauth_token

        ct1 = encrypt_oauth_token("same-token")
        ct2 = encrypt_oauth_token("same-token")
        assert ct1 != ct2  # unique nonce each time

    def test_ciphertext_includes_nonce(self):
        from app.core.security import encrypt_oauth_token

        ct = encrypt_oauth_token("token")
        # First 12 bytes are nonce; rest is ciphertext+tag (>= 16 bytes tag)
        assert len(ct) >= 12 + 16

    def test_tampered_ciphertext_rejected(self):
        from cryptography.exceptions import InvalidTag

        from app.core.security import decrypt_oauth_token, encrypt_oauth_token

        ct = bytearray(encrypt_oauth_token("token"))
        ct[-1] ^= 0xFF  # flip last bit
        with pytest.raises(InvalidTag):
            decrypt_oauth_token(bytes(ct))

    def test_empty_string(self):
        from app.core.security import decrypt_oauth_token, encrypt_oauth_token

        assert decrypt_oauth_token(encrypt_oauth_token("")) == ""

    def test_long_token(self):
        from app.core.security import decrypt_oauth_token, encrypt_oauth_token

        long_token = "x" * 4096
        assert decrypt_oauth_token(encrypt_oauth_token(long_token)) == long_token

    def test_unicode_token(self):
        from app.core.security import decrypt_oauth_token, encrypt_oauth_token

        token = "ya29.café-token-üñícode"  # noqa: S105
        assert decrypt_oauth_token(encrypt_oauth_token(token)) == token
