"""Per-account limits on uploading a photo, on saving one and on Regenerate, and Retry-After
on every 429."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException, Request

from app.core.auth import get_current_user
from app.core.database import get_db
from app.middleware import rate_limit
from app.routers.v1 import entries, photos


@pytest.fixture
def api(monkeypatch):
    """The real app and limiter with no database. The account is the X-Account header; the
    work behind both routes stops at a 418, after the limit has been counted."""
    from app.main import create_app

    async def account(request: Request):
        user = SimpleNamespace(id=request.headers["X-Account"])
        request.state.user = user
        return user

    async def stop(*args, **kwargs):
        raise HTTPException(status_code=418, detail="reached")

    app = create_app()
    app.dependency_overrides[get_current_user] = account
    app.dependency_overrides[get_db] = lambda: None
    # What an upload does first once its body is read, and it needs the database.
    monkeypatch.setattr(photos, "photo_fingerprint", lambda *args: b"")
    monkeypatch.setattr(photos, "_stored_before", stop)
    monkeypatch.setattr(photos, "_readable_photo", stop)
    monkeypatch.setattr(entries, "_get_entry_or_404", stop)
    rate_limit.limiter.reset()
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    rate_limit.limiter.reset()


async def _post(api, path: str, account: str) -> httpx.Response:
    return await api.post(path, headers={"X-Account": account}, content=b"x")


def _regenerate(entry: uuid.UUID) -> str:
    return f"/v1/entries/{entry}/regenerate"


async def test_photo_uploads_are_limited_per_account(api):
    for _ in range(1000):
        assert (await _post(api, "/v1/photos", "a")).status_code == 418

    refused = await _post(api, "/v1/photos", "a")

    assert refused.status_code == 429
    # The upload queue waits this long, then goes on.
    assert 0 < int(refused.headers["Retry-After"]) <= 600
    assert (await _post(api, "/v1/photos", "b")).status_code == 418


async def test_regenerate_is_limited_per_account_over_all_entries(api):
    for _ in range(60):
        assert (await _post(api, _regenerate(uuid.uuid4()), "a")).status_code == 418

    refused = await _post(api, _regenerate(uuid.uuid4()), "a")

    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 3600
    assert (await _post(api, _regenerate(uuid.uuid4()), "b")).status_code == 418


async def test_saving_photos_is_limited_per_account_over_all_photos(api):
    async def save(account: str) -> httpx.Response:
        path = f"/v1/photos/{uuid.uuid4()}/copy"
        return await api.get(path, headers={"X-Account": account})

    for _ in range(300):
        assert (await save("a")).status_code == 418

    refused = await save("a")

    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 600
    assert (await save("b")).status_code == 418
