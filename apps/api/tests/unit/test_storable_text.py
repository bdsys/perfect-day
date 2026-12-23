"""Null characters and half emoji: dropped from every request body that carries text."""

from __future__ import annotations

import typing
from collections.abc import Iterator

import httpx
import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel

from app.core.text import InputModel, storable
from app.routers.v1.developer_messages import DeveloperMessageIn
from app.routers.v1.diaries import DiaryCreate
from app.routers.v1.rules import RuleCreate
from app.routers.v1.talk import CommentIn

HALF = "\ud83d"  # the first half of an emoji


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("plain é 日 😀", "plain é 日 😀"),
        ("a\x00b", "ab"),
        (f"cut{HALF}", "cut"),
        ("\ude00cut", "cut"),
        (("loc", f"k{HALF}"), ["loc", "k"]),  # where a validation error happened
        ({"k\x00": [HALF, {"v": "x\x00"}], "n": 1, "z": None}, {"k": ["", {"v": "x"}], "n": 1, "z": None}),  # noqa: E501
    ],
)
def test_storable(given, kept):
    assert storable(given) == kept


def test_very_deep_json_is_cut_not_followed():
    deep: list = []
    for _ in range(5000):
        deep = [deep]
    storable(deep)  # no RecursionError


def test_bodies_are_cleaned_before_their_own_rules():
    message = DeveloperMessageIn(body=f"Hi{HALF}", callback_email="me@example.org")
    assert message.body == "Hi"
    assert CommentIn(body=f"\x00Nice {HALF}").body == "Nice"
    assert DiaryCreate(name=f"Maya{HALF}", timezone="UTC").name == "Maya"
    with pytest.raises(ValueError, match="at least 1 character"):
        DiaryCreate(name="\x00", timezone="UTC")
    rule = RuleCreate(name="r", condition={"op": "contains", "value": f"swim{HALF}"})
    assert rule.condition["value"] == "swim"


async def test_a_refused_body_with_half_an_emoji_is_422_not_500():
    """The refusal repeats the input, which must be writable too. A body that isn't an
    object never reaches the model's own cleaning."""
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
        for body in (r'"\ud83d"', r'{"email": "\ud83d", "password": "x"}'):
            r = await api.post(
                "/v1/auth/login", content=body, headers={"Content-Type": "application/json"}
            )
            assert r.status_code == 422, r.text


# --- every route -----------------------------------------------------------------


def _routes(routes) -> Iterator[APIRoute]:
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):
            yield from _routes(r.original_router.routes)
        elif hasattr(r, "routes"):
            yield from _routes(r.routes)


def _has_text(annotation) -> bool:
    if isinstance(annotation, type):
        if issubclass(annotation, BaseModel):
            return any(_has_text(f.annotation) for f in annotation.model_fields.values())
        # EmailStr is text too; a bare dict or list can hold anything.
        return annotation in (str, dict, list) or annotation.__name__ == "EmailStr"
    if typing.get_origin(annotation) is typing.Literal:
        return False
    return any(_has_text(a) for a in typing.get_args(annotation))


def _models(annotation) -> Iterator[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
    for a in typing.get_args(annotation):
        yield from _models(a)


def test_every_body_with_text_is_an_input_model():
    from app.main import create_app

    checked, missing = set(), set()
    for route in _routes(create_app().router.routes):
        for param in route.dependant.body_params:
            for model in _models(param.field_info.annotation):
                if _has_text(model):
                    checked.add(model.__name__)
                    if not issubclass(model, InputModel):
                        missing.add(f"{model.__module__}.{model.__name__}")
    assert {"EntryPatch", "RuleCreate", "PublicRsvpIn", "RegisterRequest"} <= checked
    assert not missing, "request bodies with text must extend app.core.text.InputModel"
