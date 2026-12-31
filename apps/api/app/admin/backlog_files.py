"""The backlog's item files on the `backlog` branch: read, write and check (tracker row 171).

Used by the admin panel and by scripts/backlog.py, which runs without any installed package,
in cloud sessions too: standard library only, and nothing newer than Python 3.12.
Design: docs/superpowers/specs/2026-12-31-backlog-viewer-design.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

STATES = ("idea", "ready", "design", "building", "waiting", "live", "done", "dropped")
CLOSED = frozenset({"done", "dropped"})
SIZES = ("", "S", "M", "L")
FIELDS = ("title", "state", "waits_on", "due", "size", "prs", "updated")
ANDREW = "Andrew"
ID_RE = re.compile(r"^(?:[A-Z]{1,2}-)?\d{1,4}(?:\.\d{1,2})?\Z")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class BadItem(ValueError):
    """A file that can't be read as an item; the message names the field."""


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    state: str
    waits_on: str
    due: date | None
    size: str
    prs: tuple[int, ...]
    updated: datetime
    body: str


def _fields(head: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in head.split("\n"):
        name, colon, value = line.partition(":")
        if not colon or name not in FIELDS:
            raise BadItem(f"not a field: {line[:60]!r}")
        if name in values:
            raise BadItem(f"{name} is there twice")
        values[name] = value.strip()
    return values


def _time(value: str) -> datetime:
    for fmt in (TIME_FORMAT, "%Y-%m-%dT%H:%MZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise BadItem(f"updated is not a time like 2026-12-31T19:00:05Z: {value[:40]!r}")


def _due(value: str) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise BadItem(f"due is not a date like 2027-01-04: {value[:40]!r}") from None


def _prs(value: str) -> tuple[int, ...]:
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not all(re.fullmatch(r"[0-9]{1,7}", p) for p in parts):
        raise BadItem(f"prs is not numbers separated by commas: {value[:40]!r}")
    return tuple(int(p) for p in parts)


def parse_item(item_id: str, text: str) -> Item:
    if not ID_RE.match(item_id):
        raise BadItem(f"not an id: {item_id[:40]!r}")
    text = text.replace("\r\n", "\n")
    head, _, body = text.partition("\n\n")
    if not head.strip():
        raise BadItem("title is missing")
    values = _fields(head.rstrip("\n"))
    if not values.get("title"):
        raise BadItem("title is missing")
    state = values.get("state", "")
    if state not in STATES:
        raise BadItem(f"state is {state[:40]!r}, not one of {', '.join(STATES)}")
    waits_on = values.get("waits_on", "")
    if waits_on and waits_on != ANDREW and not ID_RE.match(waits_on):
        raise BadItem(f"waits_on is neither {ANDREW} nor an id: {waits_on[:40]!r}")
    size = values.get("size", "")
    if size not in SIZES:
        raise BadItem(f"size is {size[:40]!r}, not S, M or L")
    return Item(
        id=item_id,
        title=values["title"],
        state=state,
        waits_on=waits_on,
        due=_due(values.get("due", "")),
        size=size,
        prs=_prs(values.get("prs", "")),
        updated=_time(values.get("updated", "")),
        body=body.strip("\n"),
    )


def render_item(item: Item) -> str:
    values = {
        "title": item.title,
        "state": item.state,
        "waits_on": item.waits_on,
        "due": item.due.isoformat() if item.due else "",
        "size": item.size,
        "prs": ", ".join(str(n) for n in item.prs),
        "updated": item.updated.astimezone(UTC).strftime(TIME_FORMAT),
    }
    head = "\n".join(f"{name}: {values[name]}".rstrip() for name in FIELDS)
    return f"{head}\n\n{item.body}\n" if item.body else f"{head}\n"


def parse_order(text: str) -> list[str]:
    lines = (line.strip() for line in text.splitlines())
    return [line for line in lines if line and not line.startswith("#")]


_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_EMAIL_FINE = re.compile(r"(?:example\.(?:com|org|net)|perfectday\.andrewlass\.com)\Z", re.I)
_HOME_ADDRESS = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.]*\d)"
)
_KEY = re.compile(
    r"\b(?:gh[pousr]_|github_pat_|sk-|AKIA|glsa_|glc_|re_[A-Za-z0-9]{8})[A-Za-z0-9_-]{8,}"
    r"|-----BEGIN"
)


def refusal(text: str) -> str | None:
    """Why this text may not go on a public branch, without repeating it; None if it may.

    It catches slips, not every personal detail: names and stories are up to the writer.
    """
    if _KEY.search(text):
        return "it holds what looks like a key or password"
    if any(not _EMAIL_FINE.match(m[1]) for m in _EMAIL.finditer(text)):
        return "it holds an email address"
    if _HOME_ADDRESS.search(text):
        return "it holds a home network address"
    return None
