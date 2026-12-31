""" "Open this.html": a diary to read in any browser, without the app or the internet.

It is made from what `data.json` says of the same entries, so it can't tell more. No script,
and nothing is fetched from a website; what people typed is only ever text (autoescape).
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, tzinfo
from itertools import groupby
from pathlib import Path
from typing import Any
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader

from app.services.export.contents import CommentX, EntryX, ReactionX
from app.services.photo_ingest import zone_named
from app.services.viewer_entry import ViewerWeather
from app.services.zip_stream import SmallFile

NAME = "Open this.html"
_PAGES = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)
_MARKS = {"draft": "Draft", "just_us": "Just for us"}
# As apps/web/src/lib/talk.ts REACTIONS.
_REACTIONS = {"like": "👍", "love": "❤️", "laugh": "😂", "cry": "😢", "yay": "🎉"}
_NOBODY = ("Perfect Day", "Someone")
_NOT_IN_BROWSERS = (".heic", ".heif")


def _day(day: date) -> str:
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


def _short(day: date) -> str:
    return f"{day:%b} {day.day}"


def _zone(*names: str | None) -> tzinfo:
    """The first that this computer knows. The app takes older names that it may not."""
    return next((zone for name in names if (zone := zone_named(name))), UTC)


def _at(at: datetime, zone: tzinfo) -> str:
    here = at.astimezone(zone)
    clock = f"{here.hour % 12 or 12}:{here:%M %p}"
    return f"{_short(here)}, {here.year} at {clock}{' (UTC)' if zone is UTC else ''}"


def _and(names: Sequence[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def _degrees(celsius: float | None, unit: str) -> str | None:
    """Half up, as apps/web/src/lib/temperature.ts, so that both say the same."""
    if celsius is None or not math.isfinite(celsius):
        return None
    value = celsius * 9 / 5 + 32 if unit == "F" else celsius
    return f"{math.floor(value + 0.5)}°{unit}"


def _weather(days: Sequence[ViewerWeather], unit: str) -> list[str]:
    lines = []
    for w in days:
        sky = None if w.condition in (None, "unknown") else w.condition
        low, high = _degrees(w.temperature_min_c, unit), _degrees(w.temperature_max_c, unit)
        said = ", ".join(filter(None, [sky, " to ".join(filter(None, [low, high]))]))
        if said:
            named = len(days) > 1 and w.date
            lines.append(f"{_short(date.fromisoformat(w.date))}: {said}" if named else said)  # type: ignore[arg-type]
    return lines


def _reactions(reactions: Sequence[ReactionX]) -> list[str]:
    return [
        f"{emoji} {_and([r.by for r in reactions if r.kind == kind])}"
        for kind, emoji in _REACTIONS.items()
        if any(r.kind == kind for r in reactions)
    ]


def _comments(all_: Sequence[CommentX], zone: tzinfo, to: uuid.UUID | None = None) -> list[Any]:
    """Those under *to*, or the ones that aren't replies, each with its replies."""
    return [
        {
            "by": f"{c.by} replied" if to else c.by,
            "at": _at(c.at, zone),
            "text": c.text,
            "gif": c.gif,
            "reactions": _reactions(c.reactions),
            "replies": _comments(all_, zone, c.id) if to is None else [],
        }
        for c in all_
        if c.reply_to == to
    ]


def _place(e: EntryX) -> str | None:
    """As apps/web/src/components/EntryPlace.tsx placeLine says it."""
    if not e.place or e.place_from != "photo":
        return e.place
    far = "; closest location found, further than 25 km away" if e.place_far else ""
    return f"{e.place} (From a photo{far})"


def _entry(e: EntryX, shown: Mapping[uuid.UUID, str], unit: str, zone: str) -> dict[str, Any]:
    here = _zone(e.time_zone, zone)
    about = [
        _place(e),
        f"With {_and(e.tagged)}" if e.tagged else None,
        *_weather(e.weather, unit),
        # Not who wrote the words: the AI may have, or somebody changed what it wrote.
        f"Added by {e.made_by}" if e.made_by not in _NOBODY else None,
    ]
    return {
        "mark": _MARKS.get(e.status),
        "title": e.title,
        "days": _day(e.day) + (f" to {_day(e.last_day)}" if e.last_day else ""),
        "about": [line for line in about if line],
        "text": e.text,
        "photos": [
            {"src": quote(shown[p]), "picture": not shown[p].endswith(_NOT_IN_BROWSERS)}
            for p in e.photo_ids
            if p in shown
        ],
        "reactions": _reactions(e.reactions),
        "comments": _comments(e.comments, here),
    }


def write(
    *,
    name: str,
    time_zone: str,
    entries: Sequence[EntryX],
    shown: Mapping[uuid.UUID, str],
    unit: str,
    whole: bool,
) -> SmallFile:
    """*entries* by day. *shown*: what each photo to look at is called in the same zip.
    *whole*: False when the diary is divided over several files."""
    months = [
        {
            "id": f"{first:%Y-%m}",
            "name": f"{first:%B %Y}",
            "entries": [_entry(e, shown, unit, time_zone) for e in group],
        }
        for first, group in groupby(entries, key=lambda e: e.day.replace(day=1))
    ]
    span = ""
    if entries:
        first, last = _day(entries[0].day), _day(max(e.last_day or e.day for e in entries))
        span = f"{first}. " if first == last else f"{first} to {last}. "
    html = _PAGES.get_template("open_this.html").render(
        name=name,
        span=span,
        count="1 entry" if len(entries) == 1 else f"{len(entries)} entries",
        whole=whole,
        months=months,
        photos=any(p in shown for e in entries for p in e.photo_ids),
        geonames=any(e.place and e.place_from == "photo" for e in entries),
        open_meteo=any(e.place or _weather(e.weather, unit) for e in entries),
    )
    return SmallFile(NAME, html.encode())
