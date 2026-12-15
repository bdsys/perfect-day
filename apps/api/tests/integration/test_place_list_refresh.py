"""Loading and refreshing the offline town list (tracker row 89)."""

from __future__ import annotations

import io
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Place, PlaceListStatus
from app.services.places import iter_place_files, replace_place_list
from app.workers import place_list
from app.workers.place_list import refresh_place_list
from tests.fixtures.factories import make_diary, make_entry, make_user

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "geonames"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _small_lists_pass():
    with patch.object(place_list, "MIN_ROWS", 1):
        yield


def _factory(db_session):
    @asynccontextmanager
    async def _session():
        yield db_session

    return _session


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(FIXTURES / "cities1000.txt", "cities1000.txt")
    return buf.getvalue()


class _Server:
    """Stands in for download.geonames.org."""

    def __init__(self, *, html: bool = False):
        self.requests: list[str] = []
        self.html = html

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            name = request.url.path.rsplit("/", 1)[-1]
            self.requests.append(name)
            if self.html:
                return httpx.Response(200, text="<html>Service unavailable</html>")
            if name == "cities1000.zip":
                return httpx.Response(200, content=_zip_bytes())
            return httpx.Response(200, content=(FIXTURES / name).read_bytes())

        return httpx.MockTransport(handle)


def _settings(shipped: Path, max_age: int = 30):
    from app.core.config import get_settings

    s = get_settings().model_copy(
        update={"place_list_dir": str(shipped), "place_list_max_age_days": max_age}
    )
    return patch.object(place_list, "get_settings", lambda: s)


async def _count(db) -> int:
    return (await db.execute(select(func.count()).select_from(Place))).scalar_one()


async def _loaded_days_ago(db, days: int):
    await replace_place_list(
        db, iter_place_files(FIXTURES), source_date=date(2026, 11, 1), min_rows=1
    )
    status = await db.get(PlaceListStatus, 1)
    status.loaded_at = NOW - timedelta(days=days)
    await db.commit()


async def _run(db_session, server: _Server, shipped: Path, max_age: int = 30) -> str:
    with _settings(shipped, max_age), patch("app.workers.tasks.refresh_entry_location.delay"):
        return await refresh_place_list(_factory(db_session), now=NOW, transport=server.transport())


async def test_empty_list_loads_the_shipped_copy(db_session, tmp_path):
    server = _Server()
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner=owner)
    unnamed = await make_entry(db_session, diary, entry_date=date(2026, 5, 16))
    unnamed.location_source, unnamed.lat, unnamed.lon = "photo", 47.6, -122.3
    named = await make_entry(db_session, diary, entry_date=date(2026, 5, 17))
    named.location_source, named.location_name = "parent", "Grandma's house"
    named.lat, named.lon = 47.6, -122.3
    await db_session.commit()
    unnamed_id = str(unnamed.id)

    with _settings(FIXTURES), patch("app.workers.tasks.refresh_entry_location.delay") as queued:
        result = await refresh_place_list(
            _factory(db_session), now=NOW, transport=server.transport()
        )

    assert result == "loaded_shipped"
    assert await _count(db_session) == 8
    assert server.requests == []
    assert [c.args[0] for c in queued.call_args_list] == [unnamed_id]


async def test_empty_list_without_a_shipped_copy_downloads(db_session, tmp_path):
    server = _Server()
    assert await _run(db_session, server, tmp_path) == "downloaded"
    assert await _count(db_session) == 8
    assert sorted(server.requests) == ["admin1CodesASCII.txt", "cities1000.zip", "countryInfo.txt"]


async def test_a_stale_list_is_replaced(db_session, tmp_path):
    await _loaded_days_ago(db_session, 31)
    server = _Server()

    assert await _run(db_session, server, tmp_path) == "downloaded"

    db_session.expire_all()
    status = await db_session.get(PlaceListStatus, 1)
    assert status.loaded_at > NOW - timedelta(days=1)
    assert status.source_date == NOW.date()


async def test_a_fresh_list_is_left_alone(db_session, tmp_path):
    await _loaded_days_ago(db_session, 10)
    server = _Server()
    assert await _run(db_session, server, tmp_path) == "fresh"
    assert server.requests == []


async def test_zero_days_turns_refreshing_off(db_session, tmp_path):
    await _loaded_days_ago(db_session, 400)
    server = _Server()
    assert await _run(db_session, server, tmp_path, max_age=0) == "off"
    assert server.requests == []


async def test_zero_days_still_loads_the_shipped_copy_into_an_empty_list(db_session):
    server = _Server()
    assert await _run(db_session, server, FIXTURES, max_age=0) == "loaded_shipped"
    assert server.requests == []


async def test_a_broken_download_keeps_the_old_list_and_waits_a_day(db_session, tmp_path):
    await _loaded_days_ago(db_session, 31)
    server = _Server(html=True)

    assert await _run(db_session, server, tmp_path) == "failed"

    assert await _count(db_session) == 8
    db_session.expire_all()
    status = await db_session.get(PlaceListStatus, 1)
    assert status.last_error
    assert status.last_error_at is not None
    assert status.loaded_at == NOW - timedelta(days=31)

    server.requests.clear()
    assert await _run(db_session, server, tmp_path) == "waiting"
    assert server.requests == []


async def test_a_refresh_already_running_wins(db_session, db_engine, tmp_path):
    async with AsyncSession(db_engine) as other:
        await other.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": place_list.LOCK_KEY})
        server = _Server()
        assert await _run(db_session, server, tmp_path) == "busy"
        assert server.requests == []
        await other.rollback()
