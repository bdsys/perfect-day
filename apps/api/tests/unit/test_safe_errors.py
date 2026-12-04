"""What an error may say in production logs and saved errors (tracker row 78).

The made-up title must never come out; the kind of error must.
"""

from __future__ import annotations

import asyncpg.exceptions as pg
import httpx
import pytest
import sqlalchemy.exc
from pydantic import BaseModel, ValidationError

from app.core.redact import ScrubbedError, safe_error_text, safe_traceback, scrubbing_on

T = "Zebra Recital Xq7"


def check_violation() -> pg.CheckViolationError:
    return pg.CheckViolationError.new(
        {
            "M": 'new row for relation "events" violates check constraint "ck_events_kind"',
            "D": f"Failing row contains ({T}, x)",
            "C": "23514",
            "n": "ck_events_kind",
            "t": "events",
            "S": "ERROR",
        }
    )


def wrapped(orig: BaseException) -> sqlalchemy.exc.IntegrityError:
    return sqlalchemy.exc.IntegrityError("INSERT INTO events (title) VALUES ($1)", (T,), orig)


@pytest.mark.parametrize(
    ("env", "on"),
    [("dev", False), ("test", False), ("production", True), ("prod", True), ("", True)],
)
def test_scrubbing_on(env, on):
    assert scrubbing_on(env) is on


def test_integrity_error_keeps_first_line_only():
    text = safe_error_text(wrapped(check_violation()))
    assert T not in text
    assert "CheckViolationError" in text
    assert 'violates check constraint "ck_events_kind"' in text
    assert "DETAIL" not in text and "INSERT" not in text


def test_raw_asyncpg_integrity_error():
    text = safe_error_text(check_violation())
    assert T not in text
    assert text.startswith("CheckViolationError: new row for relation")


def test_other_database_error_drops_message():
    err = pg.InvalidTextRepresentationError.new(
        {"M": f'invalid input syntax for type uuid: "{T}"', "C": "22P02", "S": "ERROR"}
    )
    text = safe_error_text(sqlalchemy.exc.DBAPIError("SELECT $1::uuid", (T,), err))
    assert T not in text
    assert "InvalidTextRepresentationError" in text and "22P02" in text


def test_asyncpg_argument_error_drops_message():
    err = pg.DataError(f"invalid input for query argument $1: '{T}' (an integer is required)")
    text = safe_error_text(wrapped(err))
    assert T not in text
    assert "DataError" in text


def test_pydantic_input_dropped():
    class M(BaseModel):
        title: int

    with pytest.raises(ValidationError) as info:
        M(title=T)
    text = safe_error_text(info.value)
    assert T not in text
    assert "ValidationError" in text and "title" in text


def test_httpx_query_dropped():
    request = httpx.Request("GET", "https://nominatim.example/search?q=Zebra%20Recital%20Xq7#x")
    response = httpx.Response(500, request=request)
    err = httpx.HTTPStatusError(
        f"Server error '500' for url '{request.url}'", request=request, response=response
    )
    text = safe_error_text(err)
    assert "Zebra" not in text and "?q=" not in text and "#x" not in text
    assert "nominatim.example/search" in text


def test_generic_kept_and_cut():
    assert safe_error_text(KeyError("summary")) == "KeyError: 'summary'"
    text = safe_error_text(ValueError("x" * 2000))
    assert len(text) <= len("ValueError: ") + 500


def test_chain_and_traceback():
    try:
        try:
            raise wrapped(check_violation())
        except sqlalchemy.exc.IntegrityError as e:
            raise RuntimeError("wrap") from e
    except RuntimeError as outer:
        tb = safe_traceback(outer)
    assert T not in tb
    assert "test_safe_errors.py" in tb
    assert "CheckViolationError" in tb and "RuntimeError: wrap" in tb


def test_scrubbed_error_not_wrapped_twice():
    assert safe_error_text(ScrubbedError("IntegrityError: x")) == "IntegrityError: x"


def test_empty_integrity_message_does_not_raise():
    err = pg.UniqueViolationError.new({"M": "", "C": "23505", "S": "ERROR"})
    assert safe_error_text(err).startswith("UniqueViolationError")


def test_an_error_that_cannot_be_read_gives_its_type():
    class Unreadable(Exception):
        def __str__(self):
            raise RuntimeError("no")

    assert safe_error_text(Unreadable()) == "Unreadable"
    assert "Unreadable" in safe_traceback(Unreadable())
