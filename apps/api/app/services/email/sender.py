"""Sending one email (row 127): Resend over httpx, or (dev and test, no key) a log line.

Never logs or keeps a body: a SendError holds the HTTP status and Resend's error name only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx
import structlog

from app.core.config import get_settings
from app.services.sharing import mask_email

log = structlog.get_logger()

TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str
    headers: dict[str, str]
    idempotency_key: str


# Which of Resend's limits a 429 hit (https://resend.com/docs/api-reference/rate-limit.md):
# "rate" is requests per second (10 a team by default), "daily" the free plan's 100 a UTC
# day, "monthly" the plan's month.
Limit = Literal["rate", "daily", "monthly"]
_LIMITS: dict[str, Limit] = {
    "rate_limit_exceeded": "rate",
    "daily_quota_exceeded": "daily",
    "monthly_quota_exceeded": "monthly",
}


class SendError(Exception):
    """A send that did not go. `code` is safe to store and log (never body text).

    `limit` is set when Resend refused for one of its limits: not the mail's fault, so
    the attempt does not count. `retry_after` is Resend's `retry-after`, in seconds."""

    def __init__(
        self,
        code: str,
        *,
        retryable: bool,
        limit: Limit | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.limit = limit
        self.retry_after = retry_after


def _retry_after(value: str | None) -> float | None:
    """Seconds from a `retry-after` header, or None when it is missing or not a number."""
    try:
        seconds = float(value) if value is not None else None
    except ValueError:
        return None
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


# Names that can never receive mail (RFC 2606, RFC 6761). The deploy's smoke test signs up
# smoke+<n>@example.com, and a sign-up sends a confirm email: mail to these only bounces,
# uses the day's sending allowance and hurts how mail services treat the domain.
RESERVED_TLDS = frozenset({"test", "example", "invalid", "localhost"})
RESERVED_DOMAINS = frozenset({"example.com", "example.net", "example.org"})


def undeliverable(address: str) -> bool:
    """True when the address's domain is reserved for tests and examples."""
    domain = address.rpartition("@")[2].strip().rstrip(".").lower()
    if domain.rpartition(".")[2] in RESERVED_TLDS:
        return True
    return any(domain == d or domain.endswith("." + d) for d in RESERVED_DOMAINS)


class Sender(Protocol):
    # True when send() really delivers mail (Resend); the log sender only logs.
    delivers: bool

    async def send(self, msg: OutgoingEmail) -> str:
        """Send `msg`; return the provider's id for it."""
        ...


class ResendSender:
    delivers = True

    def __init__(self, api_key: str, url: str, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._url = url
        self._client = client

    async def send(self, msg: OutgoingEmail) -> str:
        payload = {
            "from": get_settings().email_from,
            "to": [msg.to],
            "subject": msg.subject,
            "text": msg.text,
            "html": msg.html,
            "headers": msg.headers,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Idempotency-Key": msg.idempotency_key,
        }
        try:
            if self._client is not None:
                resp = await self._client.post(self._url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
                    resp = await client.post(self._url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise SendError("network", retryable=True) from exc

        if resp.status_code == 200:
            try:
                return str(resp.json()["id"])
            except (ValueError, KeyError, TypeError) as exc:
                raise SendError("200:no_id", retryable=False) from exc

        name = "unknown"
        try:
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("name"), str):
                name = body["name"][:60]
        except ValueError:
            pass
        code = f"{resp.status_code}:{name}"
        if resp.status_code == 429:
            raise SendError(
                code,
                retryable=True,
                limit=_LIMITS.get(name, "rate"),
                retry_after=_retry_after(resp.headers.get("retry-after")),
            )
        raise SendError(code, retryable=resp.status_code >= 500)


class LogSender:
    """Used when RESEND_API_KEY is empty (local, tests): logs, sends nothing."""

    delivers = False

    async def send(self, msg: OutgoingEmail) -> str:
        log.info("email_logged", to=mask_email(msg.to), subject=msg.subject)
        return "log-" + msg.idempotency_key


def get_sender() -> Sender | None:
    """Resend when a key is set. Without one, the log sender in dev and test only; anywhere
    else (production) there is no sender, and the outbox's rows wait as pending until a
    key is set (ruling R18): the log sender would mark them sent and nobody would get them."""
    s = get_settings()
    if s.resend_api_key:
        return ResendSender(s.resend_api_key, s.resend_api_url)
    if s.env in ("dev", "test"):
        return LogSender()
    return None
