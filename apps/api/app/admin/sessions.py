"""Admin panel sessions and sign-in lockout, kept in Redis (tracker row 62).

The cookie holds a random token; Redis holds the session under the token's SHA-256, so
a copy of Redis gives no usable cookie. Each record is signed (HMAC-SHA256) with a key
derived from MASTER_SECRET, so writing to Redis, which the web container can reach, can't
mint or change a session; an unsigned or changed record counts as no session. A session
ends after 30 minutes idle or 8 hours in all, and on sign-out.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import get_settings

IDLE_SECONDS = 1800
ABSOLUTE_SECONDS = 28800
REAUTH_SECONDS = 900
MAX_FAILS = 5
FAIL_WINDOW_SECONDS = 900
LOCK_SECONDS = 900
COOKIE = "pd_admin"
LOGIN_COOKIE = "pd_admin_login"


@dataclass
class AdminSession:
    token_hash: str
    user_id: uuid.UUID
    csrf: str
    created_at: datetime
    last_seen: datetime
    reauth_at: datetime


REDIS_TIMEOUT = 3  # seconds: a hung Redis fails a panel request instead of hanging it


@lru_cache
def get_redis_sync() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url,
        socket_timeout=REDIS_TIMEOUT,
        socket_connect_timeout=REDIS_TIMEOUT,
        retry=Retry(NoBackoff(), 0),  # redis-py 8 retries 3 times by default
    )


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _key(token_hash: str) -> str:
    return f"admin:session:{token_hash}"


def _mac(key: str, value: str) -> str:
    secret = hmac.new(
        get_settings().master_secret.encode(), b"perfect-day admin session v1", hashlib.sha256
    ).digest()
    return hmac.new(secret, f"{key}\n{value}".encode(), hashlib.sha256).hexdigest()


def _save(r: redis.Redis, s: AdminSession) -> None:
    value = json.dumps(
        {
            "user_id": str(s.user_id),
            "csrf": s.csrf,
            "created_at": s.created_at.isoformat(),
            "last_seen": s.last_seen.isoformat(),
            "reauth_at": s.reauth_at.isoformat(),
        }
    )
    key = _key(s.token_hash)
    r.set(key, json.dumps({"v": value, "mac": _mac(key, value)}), ex=IDLE_SECONDS)


def create_session(r: redis.Redis, user_id: uuid.UUID, now: datetime) -> tuple[str, AdminSession]:
    token = secrets.token_urlsafe(32)
    s = AdminSession(
        token_hash=_hash(token),
        user_id=user_id,
        csrf=secrets.token_urlsafe(32),
        created_at=now,
        last_seen=now,
        reauth_at=now,
    )
    _save(r, s)
    return token, s


def load_session(r: redis.Redis, token: str, now: datetime) -> AdminSession | None:
    if not token:
        return None
    token_hash = _hash(token)
    raw = r.get(_key(token_hash))
    if raw is None:
        return None
    try:
        outer = json.loads(raw)
        value = outer["v"]
        if not isinstance(value, str) or not hmac.compare_digest(
            str(outer["mac"]), _mac(_key(token_hash), value)
        ):
            raise ValueError("bad signature")
        data = json.loads(value)
        s = AdminSession(
            token_hash=token_hash,
            user_id=uuid.UUID(data["user_id"]),
            csrf=data["csrf"],
            created_at=datetime.fromisoformat(data["created_at"]),
            last_seen=datetime.fromisoformat(data["last_seen"]),
            reauth_at=datetime.fromisoformat(data["reauth_at"]),
        )
    except (ValueError, KeyError, TypeError):
        r.delete(_key(token_hash))
        return None
    if (now - s.last_seen).total_seconds() > IDLE_SECONDS or (
        now - s.created_at
    ).total_seconds() > ABSOLUTE_SECONDS:
        r.delete(_key(token_hash))
        return None
    s.last_seen = now
    _save(r, s)
    return s


def end_session(r: redis.Redis, token: str) -> None:
    if token:
        r.delete(_key(_hash(token)))


def mark_reauth(r: redis.Redis, token: str, now: datetime) -> None:
    s = load_session(r, token, now)
    if s is not None:
        s.reauth_at = now
        _save(r, s)


def needs_reauth(s: AdminSession, now: datetime) -> bool:
    return (now - s.reauth_at).total_seconds() > REAUTH_SECONDS


# ---------------------------------------------------------------------------
# Lockout: 5 failures from one address in 15 minutes lock it for 15 minutes
# ---------------------------------------------------------------------------


def _fail_key(ip: str) -> str:
    return f"admin:login_fail:{ip}"


def is_locked(r: redis.Redis, ip: str) -> bool:
    count = r.get(_fail_key(ip))
    return count is not None and int(count) >= MAX_FAILS


def record_failure(r: redis.Redis, ip: str) -> None:
    key = _fail_key(ip)
    count = r.incr(key)
    if count == 1:
        r.expire(key, FAIL_WINDOW_SECONDS)
    elif count >= MAX_FAILS:
        r.expire(key, LOCK_SECONDS)


def clear_failures(r: redis.Redis, ip: str) -> None:
    r.delete(_fail_key(ip))
