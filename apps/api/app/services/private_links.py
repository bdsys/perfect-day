"""Perfect Day's own private links, kept out of what the AI is sent (row 107, Andrew 2026-12-14).

A guest's calendar entry for an invitation carries the invitation's link (`/p/{token}`). If
that guest keeps a Perfect Day diary, the scan reads the entry and its notes go to the AI,
which could copy the link into a draft that the guest's family then sees. Only links to Perfect
Day's own web host are removed, and only the private kinds:

- `/p/{token}`: an invitation, wish list or photo request (anyone with it can answer as a guest),
- `/s/{token}`: photos someone sent,
- `/invite/{token}`: an invitation to join a diary.

Everything else in the text stays as it is: other sites' links, and Perfect Day's own public
pages (the home page, sign-in, plans).
"""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlsplit

from app.core.config import get_settings

# Production's web host: always matched, so a link made by the live site is removed even when
# the scan runs somewhere else (a laptop with a real calendar connected).
PRODUCTION_WEB_HOST = "perfectday.andrewlass.com"
PRIVATE_PATHS = ("p", "s", "invite")


def _web_hosts() -> tuple[str, ...]:
    # CORS_ORIGINS holds the web app's own origin (scripts/nuc/15-update-config.sh sets it).
    hosts = {PRODUCTION_WEB_HOST}
    for origin in get_settings().cors_origins:
        netloc = urlsplit(origin).netloc.lower()
        if netloc:
            hosts.add(netloc)
    return tuple(sorted(hosts))


@lru_cache(maxsize=4)
def _pattern(hosts: tuple[str, ...]) -> re.Pattern[str]:
    host = "|".join(re.escape(h) for h in hosts)
    paths = "|".join(PRIVATE_PATHS)
    # Scheme optional; a host must be followed by the private path and a token. The rest of the
    # link (more path, a query, a `#rsvp=` secret) goes with it, up to a space, a quote or a
    # closing bracket.
    return re.compile(
        rf"(?:https?://)?(?<![\w.-])(?:{host})/(?:{paths})/[^\s\"'<>()\[\]]+",
        re.IGNORECASE,
    )


def strip_private_links(text: str) -> str:
    """`text` with Perfect Day's private links taken out and the spaces left behind tidied."""
    if not text:
        return text
    stripped = _pattern(_web_hosts()).sub("", text)
    if stripped == text:
        return text
    # Collapse runs of spaces the removal left, without touching line breaks.
    return re.sub(r"[ \t]{2,}", " ", stripped).strip()


# An email address typed into an event's text: a school's or a club's contact, say.
# The page and the agreement say the AI is never sent anyone's email address (row 112).
_EMAIL = re.compile(
    r"(?:mailto:)?[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]|<\s*>")


def strip_for_ai(text: str) -> str:
    """`text` as the AI may see it: no Perfect Day private link and no email address."""
    text = strip_private_links(text)
    if not text or "@" not in text:
        return text
    stripped = _EMPTY_BRACKETS.sub("", _EMAIL.sub("", text))
    return re.sub(r"[ \t]{2,}", " ", stripped).strip()
