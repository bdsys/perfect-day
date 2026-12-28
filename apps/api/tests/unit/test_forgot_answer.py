"""Forgot password gives one answer to everyone, after the same time, and what it sends
depends on the account. The database is faked here; tests/integration has the real one."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.middleware.rate_limit import auth_limiter
from app.routers.v1 import email as email_routes
from app.services import account_restore
from app.services.email import outbox

NOW = datetime.now(tz=UTC)
RESET, RESTORE = "Reset your Perfect Day password", "Your Perfect Day account is set to be deleted"


def _user(**changes) -> SimpleNamespace:
    values = {
        "id": uuid.uuid4(), "email": "a@example.com", "is_admin": False, "password_hash": "x",
        "email_verified_at": NOW, "deleted_at": None, "hard_delete_after": None,
        "deleted_by_admin": False,
    }
    return SimpleNamespace(**(values | changes))


PENDING = {"deleted_at": NOW, "hard_delete_after": NOW + timedelta(days=7)}


class FakeSession:
    def __init__(self, user) -> None:
        self.user = user

    async def execute(self, *_a, **_k):
        return SimpleNamespace(scalar_one_or_none=lambda: self.user)


def _ask(monkeypatch, user, queued: int = 0) -> tuple[object, list[str], float]:
    """The answer, the subjects queued, and how long after the commit the answer came."""
    subjects: list[str] = []
    committed: list[float] = []

    async def db():
        yield FakeSession(user)
        committed.append(time.monotonic())

    async def lock(_db, _id):
        return user

    async def count(_db, _id, kind, _since):
        return queued if kind == "password_reset" else 0

    async def token(*_a, **_k):
        return "raw"

    async def zone(*_a):
        return ZoneInfo("UTC")

    async def enqueue(_db, *, rendered, **_k):
        subjects.append(rendered.subject)

    monkeypatch.setattr(auth_limiter, "enabled", False)
    monkeypatch.setattr(email_routes, "lock_user", lock)
    monkeypatch.setattr(outbox, "queued_since", count)
    monkeypatch.setattr(outbox, "enqueue", enqueue)
    for module in (email_routes, account_restore):
        monkeypatch.setattr(module, "issue_token", token)
    monkeypatch.setattr(account_restore, "zone_for", zone)
    app = FastAPI()
    app.include_router(email_routes.password_router)
    app.dependency_overrides[get_db] = db
    with TestClient(app) as client:
        answer = client.post("/auth/password/forgot", json={"email": "a@example.com"})
    return answer, subjects, time.monotonic() - committed[0]


@pytest.mark.parametrize(
    ("user", "sent"),
    [
        (None, []),
        (_user(), [RESET]),
        (_user(**PENDING), [RESTORE]),
        (_user(**PENDING, password_hash=None), [RESTORE]),
        (_user(**PENDING, email_verified_at=None), []),
        (_user(**PENDING, is_admin=True), []),
        (_user(deleted_at=NOW), []),  # by an admin, before there were dates
        (_user(deleted_at=NOW, hard_delete_after=NOW - timedelta(seconds=1)), []),
        (_user(**PENDING, deleted_by_admin=True), []),  # row 142
    ],
    ids=["nobody", "active", "deleted", "deleted-google", "deleted-unconfirmed",
         "deleted-admin", "blocked", "past-deadline", "deleted-in-the-panel"],
)
def test_one_answer_for_everyone(monkeypatch, user, sent):
    monkeypatch.setattr(email_routes, "FORGOT_TAKES", 0.2)

    answer, subjects, after_commit = _ask(monkeypatch, user)

    assert (answer.status_code, answer.json()) == (202, {"accepted": True})
    assert subjects == sent
    # The wait comes after the commit, so a slower commit doesn't show either.
    assert after_commit > 0.1


@pytest.mark.parametrize("user", [_user(), _user(**PENDING)], ids=["active", "deleted"])
def test_three_an_hour(monkeypatch, user):
    monkeypatch.setattr(email_routes, "FORGOT_TAKES", 0.0)

    assert len(_ask(monkeypatch, user, queued=2)[1]) == 1
    answer, subjects, _ = _ask(monkeypatch, user, queued=3)

    assert (answer.status_code, answer.json(), subjects) == (202, {"accepted": True}, [])
