"""Web push: one encrypted line to one browser, through its maker's push service.

- The payload is encrypted for that browser (RFC 8291, `http_ece`) and padded to one
  length, so the service that relays it can neither read it nor guess from its size.
- We say who we are with a signed token (VAPID, RFC 8292). The private key is a setting made
  on the server; without a usable one the whole feature is off (`public_key()` is None).
- The browser supplies the address we post to, so only the known push services are accepted,
  when it is saved and again before every request. Redirects are not followed.
- Addresses never reach a log: a failure is the service's name and a code.
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import http_ece  # type: ignore[import-untyped]
import httpx
import jwt
import structlog
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.core.config import get_settings

log = structlog.get_logger()

Relay = Literal["apple", "google", "mozilla"]

MAX_ENDPOINT = 1000
# The three makers named on /ai, and nobody else (Microsoft's service is left out on purpose).
# Hosts: Apple's documentation, and https://github.com/pushpad/known-push-services.
_HOSTS: dict[str, Relay] = {
    "fcm.googleapis.com": "google",
    "jmt17.google.com": "google",
    "updates.push.services.mozilla.com": "mozilla",
}
_APPLE = "push.apple.com"  # under one more label, such as web.push.apple.com
# Strict on purpose: no user name, other port, fragment, backslash or space, so no two URL
# parsers can disagree about the host.
_ENDPOINT = re.compile(r"https://([a-z0-9.-]+)(?::443)?/[!-\"$-\[\]-~]*")

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# How long the service keeps a notice for a phone that is off.
TTL_SECONDS = 12 * 3600
PADDED_LENGTH = 512
_TOKEN_LIFE = 12 * 3600  # RFC 8292 allows at most 24 hours
_TOKEN_REUSE = 6 * 3600  # Apple: don't make a new one more than once an hour


def relay_of(endpoint: str) -> tuple[Relay, str] | None:
    """Whose push service *endpoint* is at, and its host; None for any other address."""
    if len(endpoint) > MAX_ENDPOINT:
        return None
    match = _ENDPOINT.fullmatch(endpoint)
    if match is None:
        return None
    host = match.group(1)
    label, _, parent = host.partition(".")
    relay = _HOSTS.get(host) or ("apple" if label and parent == _APPLE else None)
    return (relay, host) if relay else None


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


@lru_cache(maxsize=4)
def _private_key(secret: str) -> ec.EllipticCurvePrivateKey | None:
    if not secret:
        return None
    try:
        raw = bytes.fromhex(secret)
        if len(raw) != 32:
            raise ValueError
        return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    except ValueError:
        # Never the value. Phone notices stay hidden; nothing else depends on it.
        log.warning("vapid_private_key_unusable")
        return None


def _our_key() -> ec.EllipticCurvePrivateKey | None:
    return _private_key(get_settings().vapid_private_key.strip())


def public_key() -> str | None:
    """What a browser subscribes with; None while the server has no usable key."""
    key = _our_key()
    return _b64(_point(key.public_key())) if key else None


def valid_browser_keys(p256dh: str, auth: str) -> bool:
    """A point on the curve and a 16-byte secret, as RFC 8291 wants them."""
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _unb64(p256dh))
        return len(_unb64(p256dh)) == 65 and len(_unb64(auth)) == 16
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def encrypt(plaintext: bytes, p256dh: str, auth: str) -> bytes:
    """An aes128gcm body only that browser can open, under a new key pair each time."""
    return http_ece.encrypt(
        plaintext,
        private_key=ec.generate_private_key(ec.SECP256R1()),
        dh=_unb64(p256dh),
        auth_secret=_unb64(auth),
        version="aes128gcm",
    )


def padded(title: str) -> bytes:
    """`{"title": …}` plus spaces, which JSON ignores, up to one length for every notice."""
    return json.dumps({"title": title}, ensure_ascii=False).encode().ljust(PADDED_LENGTH)


_tokens: dict[tuple[str, str], tuple[str, float]] = {}


def _authorization(key: ec.EllipticCurvePrivateKey, host: str) -> str:
    public = _b64(_point(key.public_key()))
    token, made = _tokens.get((public, host), ("", 0.0))
    now = time.time()
    if not token or now - made > _TOKEN_REUSE:
        web = get_settings().web_base_url
        token = jwt.encode(
            {
                "aud": f"https://{host}",
                "exp": int(now) + _TOKEN_LIFE,
                # Who runs this server, for the push service. Must be https: or mailto:.
                "sub": web if web.startswith("https://") else "mailto:dev@example.com",
            },
            key,
            algorithm="ES256",
        )
        _tokens[(public, host)] = (token, now)
    return f"vapid t={token}, k={public}"


@dataclass(frozen=True)
class Result:
    # gone: that browser no longer listens, forget it. retry: may pass. failed: won't.
    kind: Literal["sent", "gone", "retry", "failed"]
    relay: str
    code: str


async def send(
    client: httpx.AsyncClient, *, endpoint: str, p256dh: str, auth: str, title: str
) -> Result:
    """Hand one notice to the browser's push service."""
    key, at = _our_key(), relay_of(endpoint)
    if key is None:
        return Result("failed", "none", "no_key")
    if at is None:
        return Result("gone", "none", "not_a_push_service")
    relay, host = at
    try:
        response = await client.post(
            endpoint,
            content=encrypt(padded(title), p256dh, auth),
            headers={
                "Authorization": _authorization(key, host),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(TTL_SECONDS),
                "Urgency": "normal",
            },
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:  # its text can hold the address: the type only
        return Result("retry", relay, type(exc).__name__)
    code = response.status_code
    if 200 <= code < 300:
        return Result("sent", relay, str(code))
    if code in (404, 410):
        return Result("gone", relay, str(code))
    return Result("retry" if code == 429 or code >= 500 else "failed", relay, str(code))
