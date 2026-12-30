"""The data as CSV, for a spreadsheet: one file for each kind of thing, joined by ids.

JSON has the same and is exact. Here a cell that somebody typed and that starts like a formula
gets a ' in front, because Excel would run it, and comments are written by other people.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, get_args

from pydantic import BaseModel

from app.services.export import contents as c
from app.services.viewer_entry import ViewerWeather
from app.services.zip_stream import SmallFile

NAMES: dict[type[BaseModel], str] = {
    c.AccountX: "account",
    c.SpecialDayX: "special_days",
    c.AgreedX: "agreements",
    c.MessageX: "messages_to_us",
    c.DiaryX: "diaries",
    c.PersonX: "people",
    c.RuleX: "rules",
    c.EntryX: "entries",
    c.EventX: "events",
    c.CommentX: "comments",
    c.ReactionX: "reactions",
    c.WishListX: "wish_lists",
    c.GiftX: "gifts",
    c.InvitationX: "invitations",
    c.AnswerX: "answers",
    c.PollAnswerX: "poll_answers",
    c.PhotoX: "photos",
    c.OwnCommentX: "comments_elsewhere",
}
# What the rows inside one of these say it by.
_JOINED_BY: dict[type[BaseModel], tuple[str, str]] = {
    c.DiaryX: ("diary_id", "id"),
    c.EntryX: ("entry_id", "id"),
    c.WishListX: ("wish_list_id", "id"),
    c.InvitationX: ("invitation_id", "id"),
    c.AnswerX: ("guest", "name"),
}
_LIKE_A_FORMULA = ("=", "+", "-", "@", "\t", "\r")

Rows = dict[str, list[dict[str, Any]]]


def _model_in(annotation: Any) -> type[BaseModel] | None:
    """The model in `X`, `X | None` or `list[X]`."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return next((m for a in get_args(annotation) if (m := _model_in(a))), None)


def _inside(model: type[BaseModel]) -> Iterator[tuple[str, type[BaseModel]]]:
    for field, info in model.model_fields.items():
        if inner := _model_in(info.annotation):
            yield field, inner


def _kinds(model: type[BaseModel] = c.Export) -> Iterator[type[BaseModel]]:
    for _, inner in _inside(model):
        yield inner
        yield from _kinds(inner)


def missing() -> set[type[BaseModel]]:
    """Kinds of things in the export that have no file. A test keeps this empty."""
    return set(_kinds()) - set(NAMES)


def _cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")  # as spreadsheets read it
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, list):
        value = "; ".join(str(v) for v in value)
    if isinstance(value, str) and value.startswith(_LIKE_A_FORMULA):
        return "'" + value
    return value


def _columns(model: type[BaseModel], above: list[str]) -> list[str]:
    inner = {field for field, _ in _inside(model)}
    names = [field for field in model.model_fields if field not in inner]
    if model is c.EntryX:
        at = names.index("weather")
        names[at : at + 1] = [f"weather_{field}" for field in ViewerWeather.model_fields]
        names.remove("photo_ids")  # entry_photos.csv
    return [*above, *names]


def _headers(
    model: type[BaseModel] = c.Export, above: tuple[str, ...] = ()
) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for _, inner in _inside(model):
        found[NAMES[inner]] = _columns(inner, list(above))
        joined = _JOINED_BY.get(inner)
        found |= _headers(inner, (*above, joined[0]) if joined else above)
    return found


def _collect(thing: BaseModel, above: dict[str, Any], rows: Rows) -> None:
    for field, inner in _inside(type(thing)):
        value = getattr(thing, field)
        for one in value if isinstance(value, list) else [value] if value else []:
            row = {**above, **{f: getattr(one, f) for f in inner.model_fields}}
            if isinstance(one, c.EntryX):
                row |= {f"weather_{k}": v for k, v in (one.weather or {}).items()}
                rows["entry_photos"] += [
                    {"entry_id": one.id, "photo_id": photo} for photo in one.photo_ids
                ]
            rows[NAMES[inner]].append(row)
            joined = _JOINED_BY.get(inner)
            _collect(one, above | {joined[0]: getattr(one, joined[1])} if joined else above, rows)


def files(export: c.Export) -> list[SmallFile]:
    headers = _headers() | {"entry_photos": ["entry_id", "photo_id"]}
    rows: Rows = {name: [] for name in headers}
    _collect(export, {}, rows)
    made = []
    for name, columns in headers.items():
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows([_cell(row.get(column)) for column in columns] for row in rows[name])
        # With the mark that tells Excel it is UTF-8.
        made.append(SmallFile(f"csv/{name}.csv", out.getvalue().encode("utf-8-sig")))
    return made
