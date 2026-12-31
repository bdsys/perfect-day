"""Shared by the unit tests."""

from __future__ import annotations

import sys

import pytest


@pytest.fixture(autouse=True)
def leave_no_database_engine():
    """A unit test's engine points at a database that isn't there. Left in place, it is what
    the next integration test in the same process connects to: ConnectionRefusedError, now and
    then, by the order the files happen to run in."""
    yield
    database = sys.modules.get("app.core.database")
    if database is not None:
        database._engine = database._session_factory = None
