"""Picking photos from Google Photos onto an entry. Item 14.

Google is replaced by a fake client holding a scripted picker session. The
worker's task body runs directly (not through the broker); its re-queues are
captured and run in turn, as the broker would.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import delete as sa_delete
from sqlalchemy import select, text, update

from app.core.security import encrypt_oauth_token
from app.models import DiaryPermission, EntryPhoto, OAuthToken, Photo, PhotoImport, User
from app.services.google_photos import (
    GoogleAuthError,
    GoogleSetupError,
    GoogleUnavailable,
    PickedItem,
    PickerSession,
)
from tests.integration.photo_helpers import jpeg_with_exif, read_fixture, register_and_login

PICKER = "photospicker.mediaitems.readonly"
POLL_S = 2.0
CREATED = datetime(2026, 5, 16, 9, 30, tzinfo=UTC)


def _photo(i: int, data: bytes | Exception) -> tuple[PickedItem, bytes | Exception]:
    item = PickedItem(
        id=f"g-item-{i}",
        type="PHOTO",
        create_time=CREATED,
        base_url=f"https://lh3.googleusercontent.com/base-{i}",
        mime_type="image/jpeg",
        filename=f"IMG_{i}.jpg",
    )
    return item, data


def _video(i: int) -> tuple[PickedItem, None]:
    item = PickedItem(
        id=f"g-video-{i}",
        type="VIDEO",
        create_time=CREATED,
        base_url=f"https://lh3.googleusercontent.com/video-{i}",
        mime_type="video/mp4",
        filename=f"VID_{i}.mp4",
    )
    return item, None


class FakeGoogle:
    """A scripted Google Photos Picker: one session per create_session call."""

    def __init__(self, picks=(), *, polls_until_set: int = 1):
        self.items = [item for item, _ in picks]
        self.bytes = {item.id: data for item, data in picks}
        self.polls_until_set = polls_until_set
        self.get_error: Exception | None = None
        self.create_error: Exception | None = None
        self.get_errors: list[Exception] = []  # raised once each, before get_error
        self.list_errors: list[Exception] = []  # raised once each
        self.sessions: list[str] = []
        self.max_items: list[int] = []
        self.get_calls = 0
        self.list_calls = 0
        self.downloads: list[str] = []
        self.deleted: list[str] = []
        self.tokens: list[str] = []
        self.on_download = None  # async callable(item), awaited before each download
        # What create_session reports: Google's pollingConfig.timeoutIn and expireTime.
        self.session_timeout_s: float | None = 1800.0
        self.session_expire_in: timedelta | None = timedelta(minutes=30)

    def client(self, access_token: str, transport=None):
        self.tokens.append(access_token)
        return _FakeClient(self)


class _FakeClient:
    def __init__(self, google: FakeGoogle):
        self.g = google

    async def create_session(self, max_items: int = 50) -> PickerSession:
        self.g.max_items.append(max_items)
        if self.g.create_error is not None:
            raise self.g.create_error
        sid = f"sess-{len(self.g.sessions) + 1}"
        self.g.sessions.append(sid)
        return PickerSession(
            id=sid,
            picker_uri=f"https://photos.google.com/picker/{sid}",
            items_set=False,
            poll_interval_s=POLL_S,
            timeout_s=self.g.session_timeout_s,
            expire_time=(
                None
                if self.g.session_expire_in is None
                else datetime.now(tz=UTC) + self.g.session_expire_in
            ),
        )

    async def get_session(self, session_id: str) -> PickerSession:
        self.g.get_calls += 1
        if self.g.get_errors:
            raise self.g.get_errors.pop(0)
        if self.g.get_error:
            raise self.g.get_error
        return PickerSession(
            id=session_id,
            picker_uri=f"https://photos.google.com/picker/{session_id}",
            items_set=self.g.get_calls >= self.g.polls_until_set,
            poll_interval_s=POLL_S,
            timeout_s=1800.0,
            expire_time=None,
        )

    async def list_items(self, session_id: str) -> list[PickedItem]:
        self.g.list_calls += 1
        if self.g.list_errors:
            raise self.g.list_errors.pop(0)
        return list(self.g.items)

    async def download(self, item: PickedItem) -> bytes:
        self.g.downloads.append(item.id)
        if self.g.on_download is not None:
            await self.g.on_download(item)
        data = self.g.bytes[item.id]
        if isinstance(data, Exception):
            raise data
        return data

    async def delete_session(self, session_id: str) -> None:
        self.g.deleted.append(session_id)


def _google(fake: FakeGoogle):
    return patch("app.services.google_photos.GooglePhotosClient", side_effect=fake.client)


# ---------------------------------------------------------------------------
# Setup helpers
# ---------------------------------------------------------------------------


async def _user(db_session, email: str) -> User:
    db_session.expire_all()
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


async def _connect_photos(db_session, email: str, scopes=("calendar.readonly", PICKER)) -> None:
    user = await _user(db_session, email)
    db_session.add(
        OAuthToken(
            user_id=user.id,
            provider="google",
            access_token_ciphertext=encrypt_oauth_token("ya29.picker"),
            refresh_token_ciphertext=encrypt_oauth_token("1//refresh"),
            scopes_granted=list(scopes),
            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
        )
    )
    await db_session.commit()


async def _entry(
    client, headers, entry_date: str = "2026-05-16", diary: dict | None = None
) -> tuple[dict, dict]:
    if diary is None:
        r = await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=headers)
        assert r.status_code == 201, r.text
        diary = r.json()
    r = await client.post(
        f"/v1/diaries/{diary['id']}/entries", json={"entry_date": entry_date}, headers=headers
    )
    assert r.status_code == 201, r.text
    return diary, r.json()


async def _owner_with_entry(
    client, db_session, prefix: str, *, connected: bool = True, tier: str = "plus"
):
    email = f"{prefix}@example.com"
    auth = await register_and_login(client, email)
    # Plus: these tests are about the import, not the Free plan's one-photo limit.
    # Tests with an editor use Family: editors only act as editors there.
    await db_session.execute(update(User).where(User.email == email).values(subscription_tier=tier))
    await db_session.commit()
    _, entry = await _entry(client, auth)
    if connected:
        await _connect_photos(db_session, email)
    return auth, entry


async def _start(client, auth, entry_id: str, fake: FakeGoogle) -> dict:
    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post(f"/v1/entries/{entry_id}/photo-imports", headers=auth)
    assert r.status_code == 201, r.text
    assert queued.call_count == 1
    return r.json()


async def _run_worker(import_id: str, fake: FakeGoogle, *, max_runs: int = 20):
    """Run the task body, then every re-queue it makes, until it stops.

    Returns (countdowns of each re-queue, location-refresh mock).
    """
    from app.workers.tasks import _process_photo_import

    queued: list[tuple[list, dict, float]] = []

    def _apply_async(args=None, kwargs=None, countdown=None, **_):
        queued.append((list(args or []), dict(kwargs or {}), countdown))

    pending: list[tuple[list, dict]] = [([import_id], {})]
    countdowns: list[float] = []
    with (
        _google(fake),
        patch("app.workers.tasks.process_photo_import.apply_async", side_effect=_apply_async),
        patch("app.workers.tasks.refresh_entry_location.delay") as location,
    ):
        runs = 0
        while pending:
            runs += 1
            assert runs <= max_runs, "the import never stopped re-queueing itself"
            args, kwargs = pending.pop(0)
            await _process_photo_import(*args, **kwargs)
            for a, k, c in queued:
                countdowns.append(c)
                pending.append((a, k))
            queued.clear()
    return countdowns, location


async def _import_row(db_session, import_id: str) -> PhotoImport:
    db_session.expire_all()
    return (
        await db_session.execute(select(PhotoImport).where(PhotoImport.id == uuid.UUID(import_id)))
    ).scalar_one()


async def _entry_photos(db_session, entry_id: str) -> list[Photo]:
    db_session.expire_all()
    return list(
        (
            await db_session.execute(
                select(Photo)
                .join(EntryPhoto, EntryPhoto.photo_id == Photo.id)
                .where(EntryPhoto.entry_id == uuid.UUID(entry_id))
            )
        )
        .scalars()
        .all()
    )


# ---------------------------------------------------------------------------
# Starting an import
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_import_returns_picker_uri_and_queues_task(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-create")
    fake = FakeGoogle()

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "picker_uri", "status"}
    assert body["picker_uri"] == "https://photos.google.com/picker/sess-1"
    assert body["status"] == "waiting"
    assert fake.tokens == ["ya29.picker"]
    assert "ya29" not in r.text

    queued.assert_called_once()
    assert queued.call_args.kwargs["args"] == (body["id"],)
    assert queued.call_args.kwargs["countdown"] == POLL_S

    row = await _import_row(db_session, body["id"])
    assert row.google_session_id == "sess-1"
    assert str(row.entry_id) == entry["id"]
    assert row.status == "waiting"
    assert row.expires_at is not None and row.expires_at > datetime.now(tz=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("timeout_s", "expire_in", "expected"),
    [
        # Google: stop polling after timeoutIn. expireTime (about a week) is how long the
        # picked items stay readable, not how long to wait for a pick (row 50 follow-up).
        (1800.0, timedelta(days=7), timedelta(minutes=30)),
        (7 * 86400.0, timedelta(minutes=30), timedelta(minutes=30)),
        (None, timedelta(days=7), timedelta(days=7)),
        (1800.0, None, timedelta(minutes=30)),
        (None, None, timedelta(hours=1)),
    ],
)
async def test_import_waits_until_the_earlier_of_timeout_and_expiry(
    client, db_session, timeout_s, expire_in, expected
):
    auth, entry = await _owner_with_entry(client, db_session, "pi-deadline")
    fake = FakeGoogle()
    fake.session_timeout_s = timeout_s
    fake.session_expire_in = expire_in

    before = datetime.now(tz=UTC)
    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async"):
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)
    assert r.status_code == 201, r.text

    row = await _import_row(db_session, r.json()["id"])
    assert abs(row.expires_at - (before + expected)) < timedelta(seconds=30)


@pytest.mark.asyncio
async def test_viewer_cannot_start_import(client, db_session):
    owner, entry = await _owner_with_entry(client, db_session, "pi-viewer-owner")
    viewer = await register_and_login(client, "pi-viewer@example.com")
    await _connect_photos(db_session, "pi-viewer@example.com")
    diary_id = uuid.UUID(entry["diary_id"])
    db_session.add(
        DiaryPermission(
            diary_id=diary_id,
            user_id=(await _user(db_session, "pi-viewer@example.com")).id,
            role="viewer",
        )
    )
    await db_session.commit()
    r = await client.post(f"/v1/entries/{entry['id']}/publish", headers=owner)
    assert r.status_code == 200, r.text
    fake = FakeGoogle()

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=viewer)

    assert r.status_code == 403, r.text
    assert fake.sessions == []
    queued.assert_not_called()


@pytest.mark.asyncio
async def test_editor_can_start_import_into_own_library(client, db_session):
    owner, entry = await _owner_with_entry(
        client, db_session, "pi-ed-owner", connected=False, tier="family"
    )
    editor = await register_and_login(client, "pi-editor@example.com")
    await _connect_photos(db_session, "pi-editor@example.com")
    editor_id = (await _user(db_session, "pi-editor@example.com")).id
    db_session.add(
        DiaryPermission(diary_id=uuid.UUID(entry["diary_id"]), user_id=editor_id, role="editor")
    )
    await db_session.commit()
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])

    imp = await _start(client, editor, entry["id"], fake)
    await _run_worker(imp["id"], fake)

    photos = await _entry_photos(db_session, entry["id"])
    assert [p.user_id for p in photos] == [editor_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("scopes", [None, ("calendar.readonly",)])
async def test_not_connected_returns_409(client, db_session, scopes):
    auth, entry = await _owner_with_entry(client, db_session, "pi-409", connected=False)
    if scopes is not None:
        await _connect_photos(db_session, "pi-409@example.com", scopes=scopes)
    fake = FakeGoogle()

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == "photos_not_connected"
    assert fake.sessions == []
    queued.assert_not_called()


@pytest.mark.asyncio
async def test_create_import_when_picker_api_disabled_is_503_not_409(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-not-enabled")
    fake = FakeGoogle()
    fake.create_error = GoogleSetupError("google photos 403")

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    assert r.status_code == 503, r.text
    assert r.json()["error"]["message"] == "google_photos_not_enabled"
    queued.assert_not_called()


@pytest.mark.asyncio
async def test_setup_error_in_worker_fails_the_import_not_needs_reconnect(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-setup-worker")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)
    fake.get_error = GoogleSetupError("google photos 403")

    countdowns, _ = await _run_worker(imp["id"], fake)

    assert countdowns == []
    row = await _import_row(db_session, imp["id"])
    assert row.status == "failed"


@pytest.mark.asyncio
async def test_revoked_connection_returns_409(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-409-revoked")
    user = await _user(db_session, "pi-409-revoked@example.com")
    await db_session.execute(
        update(OAuthToken)
        .where(OAuthToken.user_id == user.id)
        .values(revoked_at=datetime.now(tz=UTC))
    )
    await db_session.commit()

    with _google(FakeGoogle()):
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    assert r.status_code == 409
    assert r.json()["error"]["message"] == "photos_not_connected"


@pytest.mark.asyncio
async def test_queue_down_marks_failed_and_returns_503(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-queue-down")
    fake = FakeGoogle()

    with (
        _google(fake),
        patch(
            "app.workers.tasks.process_photo_import.apply_async",
            side_effect=ConnectionError("broker down"),
        ),
    ):
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    assert r.status_code == 503, r.text
    assert r.json()["error"]["message"] == "queue_unavailable"
    rows = (await db_session.execute(select(PhotoImport))).scalars().all()
    assert [row.status for row in rows] == ["failed"]
    assert fake.deleted == ["sess-1"]


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_time_with_no_zone_is_the_diarys(client, db_session):
    auth, _ = await _owner_with_entry(client, db_session, "pi-zone")
    r = await client.post(
        "/v1/diaries", json={"name": "NY", "timezone": "America/New_York"}, headers=auth
    )
    _, entry = await _entry(client, auth, diary=r.json())
    fake = FakeGoogle([_photo(1, jpeg_with_exif("2026:05:16 06:30:00"))])

    imp = await _start(client, auth, entry["id"], fake)
    await _run_worker(imp["id"], fake)

    (photo,) = await _entry_photos(db_session, entry["id"])
    assert photo.taken_at == datetime(2026, 5, 16, 10, 30, tzinfo=UTC)


@pytest.mark.asyncio
async def test_finished_pick_copies_attaches_and_counts(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-copy")
    fake = FakeGoogle(
        [_photo(1, read_fixture("sample.jpg")), _video(2), _photo(3, jpeg_with_exif())]
    )

    imp = await _start(client, auth, entry["id"], fake)
    _, location = await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "done"
    assert row.added_count == 2
    assert row.skipped_videos == 1
    assert row.failed_names == []

    photos = await _entry_photos(db_session, entry["id"])
    assert len(photos) == 2
    by_item = {p.external_id: p for p in photos}
    assert set(by_item) == {"g-item-1", "g-item-3"}
    assert all(p.source == "google_photos" and p.finalized_at for p in photos)
    assert by_item["g-item-1"].taken_at == CREATED  # no EXIF: Google's createTime
    assert by_item["g-item-3"].taken_at != CREATED  # EXIF wins
    assert fake.downloads == ["g-item-1", "g-item-3"]  # the video is never fetched
    links = (await db_session.scalars(select(EntryPhoto))).all()
    assert {link.added_by_user_id for link in links} == {p.user_id for p in photos}
    assert all(link.added_at is not None for link in links)

    assert fake.deleted == ["sess-1"]
    location.assert_called_once()
    assert location.call_args.args[0] == entry["id"]

    r = await client.get(f"/v1/photo-imports/{imp['id']}", headers=auth)
    assert r.status_code == 200
    assert r.json() == {
        "id": imp["id"],
        "entry_id": entry["id"],
        "status": "done",
        "added_count": 2,
        "already_there": 0,
        "skipped_videos": 1,
        "failed_names": [],
        "over_limit": 0,
        "over_storage": 0,
    }


@pytest.mark.asyncio
async def test_repicked_item_reuses_library_photo(client, db_session):
    auth, first_entry = await _owner_with_entry(client, db_session, "pi-repick")
    _, second_entry = await _entry(
        client, auth, "2026-05-17", diary={"id": first_entry["diary_id"]}
    )
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])

    first = await _start(client, auth, first_entry["id"], fake)
    await _run_worker(first["id"], fake)
    second = await _start(client, auth, second_entry["id"], fake)
    await _run_worker(second["id"], fake)

    assert fake.downloads == ["g-item-1"]  # copied once
    (in_first,) = await _entry_photos(db_session, first_entry["id"])
    (in_second,) = await _entry_photos(db_session, second_entry["id"])
    assert in_first.id == in_second.id
    library = (
        (await db_session.execute(select(Photo).where(Photo.external_id == "g-item-1")))
        .scalars()
        .all()
    )
    assert len(library) == 1
    row = await _import_row(db_session, second["id"])
    assert (row.status, row.added_count) == ("done", 1)


@pytest.mark.asyncio
async def test_one_failed_download_is_named_and_others_succeed(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-fail-one")
    fake = FakeGoogle(
        [
            _photo(1, read_fixture("sample.jpg")),
            _photo(2, GoogleUnavailable("503")),
            _photo(3, jpeg_with_exif()),
        ]
    )

    imp = await _start(client, auth, entry["id"], fake)
    _, location = await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "done"
    assert row.added_count == 2
    assert row.failed_names == ["IMG_2.jpg"]
    assert {p.external_id for p in await _entry_photos(db_session, entry["id"])} == {
        "g-item-1",
        "g-item-3",
    }
    location.assert_called_once()


@pytest.mark.asyncio
async def test_unsupported_file_is_named(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-unsupported")
    fake = FakeGoogle([_photo(1, b"%PDF-1.4 not a photo")])

    imp = await _start(client, auth, entry["id"], fake)
    _, location = await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count, row.failed_names) == ("done", 0, ["IMG_1.jpg"])
    location.assert_not_called()


@pytest.mark.asyncio
async def test_task_finishes_with_no_web_polling(client, db_session):
    """Review Focus 3: the phone tab closes mid-pick; the server finishes alone."""
    auth, entry = await _owner_with_entry(client, db_session, "pi-no-web")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))], polls_until_set=3)
    imp = await _start(client, auth, entry["id"], fake)

    def _no_web(*args, **kwargs):
        raise AssertionError("the web page polled; it must not be needed")

    with (
        patch.object(client, "get", side_effect=_no_web),
        patch.object(client, "post", side_effect=_no_web),
    ):
        countdowns, _ = await _run_worker(imp["id"], fake)

    assert fake.get_calls == 3
    assert countdowns == [POLL_S, POLL_S]  # Google's poll interval between polls
    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("done", 1)


@pytest.mark.asyncio
async def test_google_outage_while_polling_tries_again(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-poll-outage")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))], polls_until_set=2)
    fake.get_errors = [GoogleUnavailable("503")]
    imp = await _start(client, auth, entry["id"], fake)

    countdowns, _ = await _run_worker(imp["id"], fake)

    assert len(countdowns) == 1
    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("done", 1)


@pytest.mark.asyncio
async def test_listing_outage_retries_then_fails(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-list-outage")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    fake.list_errors = [GoogleUnavailable("503")] * 10
    imp = await _start(client, auth, entry["id"], fake)

    countdowns, location = await _run_worker(imp["id"], fake)

    assert fake.list_calls == 4  # the first try and 3 retries
    assert countdowns == [POLL_S, POLL_S, POLL_S]
    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("failed", 0)
    location.assert_not_called()


@pytest.mark.asyncio
async def test_listing_outage_recovers(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-list-recover")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    fake.list_errors = [GoogleUnavailable("503")] * 2
    imp = await _start(client, auth, entry["id"], fake)

    await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("done", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["google_says_401", "disconnected"])
async def test_revoked_token_marks_needs_reconnect(client, db_session, how):
    auth, entry = await _owner_with_entry(client, db_session, f"pi-reconnect-{how}")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)
    if how == "google_says_401":
        fake.get_error = GoogleAuthError("401")
    else:  # what "Disconnect Google" leaves behind: no token row
        user = await _user(db_session, f"pi-reconnect-{how}@example.com")
        await db_session.execute(sa_delete(OAuthToken).where(OAuthToken.user_id == user.id))
        await db_session.commit()

    countdowns, location = await _run_worker(imp["id"], fake)

    assert countdowns == []
    row = await _import_row(db_session, imp["id"])
    assert row.status == "needs_reconnect"
    assert fake.downloads == []
    location.assert_not_called()


@pytest.mark.asyncio
async def test_auth_error_mid_copy_keeps_what_was_added(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-reconnect-mid")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, GoogleAuthError("401"))])
    imp = await _start(client, auth, entry["id"], fake)

    _, location = await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("needs_reconnect", 1)
    location.assert_called_once()


@pytest.mark.asyncio
async def test_expired_session_marks_expired(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-expired")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))], polls_until_set=10_000)
    imp = await _start(client, auth, entry["id"], fake)
    await db_session.execute(
        update(PhotoImport)
        .where(PhotoImport.id == uuid.UUID(imp["id"]))
        .values(expires_at=datetime.now(tz=UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    countdowns, _ = await _run_worker(imp["id"], fake)

    assert countdowns == []
    assert fake.get_calls == 0
    row = await _import_row(db_session, imp["id"])
    assert row.status == "expired"


@pytest.mark.asyncio
async def test_cancel_stops_polling(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-cancel")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))], polls_until_set=10_000)
    imp = await _start(client, auth, entry["id"], fake)

    r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"

    countdowns, _ = await _run_worker(imp["id"], fake)

    assert countdowns == []
    assert fake.get_calls == 0
    assert fake.deleted == ["sess-1"]
    row = await _import_row(db_session, imp["id"])
    assert row.status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_while_copying_cancels(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-cancel-copy")
    imp = await _start(client, auth, entry["id"], FakeGoogle())
    await db_session.execute(
        update(PhotoImport).where(PhotoImport.id == uuid.UUID(imp["id"])).values(status="copying")
    )
    await db_session.commit()

    r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth)

    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert (await _import_row(db_session, imp["id"])).status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_after_done_changes_nothing(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-cancel-done")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)
    await _run_worker(imp["id"], fake)

    r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth)

    assert r.status_code == 200
    assert r.json()["status"] == "done"


@pytest.mark.asyncio
async def test_dismissed_import_not_listed(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-dismiss")
    fake = FakeGoogle()
    first = await _start(client, auth, entry["id"], fake)
    middle = await _start(client, auth, entry["id"], fake)
    last = await _start(client, auth, entry["id"], fake)

    r = await client.post(f"/v1/photo-imports/{middle['id']}/dismiss", headers=auth)
    assert r.status_code == 204, r.text

    r = await client.get(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()] == [last["id"], first["id"]]  # newest first
    assert set(r.json()[0]) == {
        "id",
        "entry_id",
        "status",
        "added_count",
        "already_there",
        "skipped_videos",
        "failed_names",
        "over_limit",
        "over_storage",
    }


@pytest.mark.asyncio
async def test_list_shows_only_the_callers_imports(client, db_session):
    owner, entry = await _owner_with_entry(client, db_session, "pi-list-owner", tier="family")
    editor = await register_and_login(client, "pi-list-editor@example.com")
    await _connect_photos(db_session, "pi-list-editor@example.com")
    db_session.add(
        DiaryPermission(
            diary_id=uuid.UUID(entry["diary_id"]),
            user_id=(await _user(db_session, "pi-list-editor@example.com")).id,
            role="editor",
        )
    )
    await db_session.commit()
    fake = FakeGoogle()
    mine = await _start(client, owner, entry["id"], fake)
    await _start(client, editor, entry["id"], fake)

    r = await client.get(f"/v1/entries/{entry['id']}/photo-imports", headers=owner)

    assert [i["id"] for i in r.json()] == [mine["id"]]


@pytest.mark.asyncio
async def test_other_users_import_404(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-mine")
    imp = await _start(client, auth, entry["id"], FakeGoogle())
    stranger = await register_and_login(client, "pi-stranger@example.com")

    for method, path in [
        ("get", f"/v1/photo-imports/{imp['id']}"),
        ("post", f"/v1/photo-imports/{imp['id']}/cancel"),
        ("post", f"/v1/photo-imports/{imp['id']}/dismiss"),
    ]:
        r = await getattr(client, method)(path, headers=stranger)
        assert r.status_code == 404, (path, r.text)

    r = await client.get(f"/v1/entries/{entry['id']}/photo-imports", headers=stranger)
    assert r.status_code == 404

    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.dismissed_at) == ("waiting", None)


@pytest.mark.asyncio
async def test_unexpected_crash_marks_failed(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-crash")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    fake.list_errors = [RuntimeError("bug")]
    imp = await _start(client, auth, entry["id"], fake)

    with pytest.raises(RuntimeError):
        await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "failed"


def test_imports_are_indexed_by_entry_and_user(sync_engine):
    from sqlalchemy import text

    with sync_engine.connect() as conn:
        indexdef = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_photo_imports_entry_user'")
        ).scalar_one()
    assert "(entry_id, user_id)" in indexdef


# ---------------------------------------------------------------------------
# Worker hardening (TR-32)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_is_not_overwritten_by_done(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-cancel-last")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)

    async def cancel_while_copying(item):
        r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth)
        assert r.json()["status"] == "cancelled"

    fake.on_download = cancel_while_copying
    await _run_worker(imp["id"], fake)

    assert (await _import_row(db_session, imp["id"])).status == "cancelled"


@pytest.mark.asyncio
async def test_sweep_failed_is_not_overwritten(client, db_session):
    from sqlalchemy import text

    from app.workers.photo_imports import sweep_stuck_imports

    auth, entry = await _owner_with_entry(client, db_session, "pi-sweep-last")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)

    async def sweep_while_copying(item):
        trg = "trg_photo_imports_updated_at"
        await db_session.execute(text(f"ALTER TABLE photo_imports DISABLE TRIGGER {trg}"))
        await db_session.execute(
            text("UPDATE photo_imports SET updated_at = :t WHERE id = :i"),
            {"t": datetime.now(tz=UTC) - timedelta(hours=2), "i": uuid.UUID(imp["id"])},
        )
        await db_session.execute(text(f"ALTER TABLE photo_imports ENABLE TRIGGER {trg}"))
        await db_session.commit()
        assert await sweep_stuck_imports() >= 1

    fake.on_download = sweep_while_copying
    await _run_worker(imp["id"], fake)

    assert (await _import_row(db_session, imp["id"])).status == "failed"


@pytest.mark.asyncio
async def test_create_session_missing_field_is_502_not_500(client, db_session):
    from app.services.google_photos import GooglePhotosClient

    auth, entry = await _owner_with_entry(client, db_session, "pi-bad-reply")

    def handler(request):
        if request.url.path.endswith("/sessions"):
            return httpx.Response(200, json={})
        raise AssertionError("unexpected request")

    real = GooglePhotosClient
    transport = httpx.MockTransport(handler)
    with (
        patch(
            "app.services.google_photos.GooglePhotosClient",
            side_effect=lambda token, transport_=None: real(token, transport=transport),
        ),
        patch("app.workers.tasks.process_photo_import.apply_async") as queued,
    ):
        r = await client.post(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)

    # The router's existing generic GoogleError answer is 502 google_error (not a 500).
    assert r.status_code == 502, r.text
    assert r.json()["error"]["message"] == "google_error"
    queued.assert_not_called()


async def _editor_import(client, db_session, prefix: str, picks):
    owner, entry = await _owner_with_entry(
        client, db_session, f"{prefix}-owner", connected=False, tier="family"
    )
    email = f"{prefix}-editor@example.com"
    editor = await register_and_login(client, email)
    await _connect_photos(db_session, email)
    editor_id = (await _user(db_session, email)).id
    db_session.add(
        DiaryPermission(diary_id=uuid.UUID(entry["diary_id"]), user_id=editor_id, role="editor")
    )
    await db_session.commit()
    fake = FakeGoogle(picks)
    imp = await _start(client, editor, entry["id"], fake)
    return entry, editor_id, fake, imp


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["removed", "downgraded"])
async def test_losing_edit_rights_mid_copy_stops(client, db_session, how):
    entry, editor_id, fake, imp = await _editor_import(
        client,
        db_session,
        f"pi-lose-{how}",
        [_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())],
    )

    async def lose_rights_during_second_download(item):
        if item.id != "g-item-2":
            return
        if how == "removed":
            stmt = sa_delete(DiaryPermission).where(DiaryPermission.user_id == editor_id)
        else:
            stmt = (
                update(DiaryPermission)
                .where(DiaryPermission.user_id == editor_id)
                .values(role="viewer")
            )
        await db_session.execute(stmt)
        await db_session.commit()

    fake.on_download = lose_rights_during_second_download
    await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "failed"
    assert row.added_count == 1
    assert fake.downloads == ["g-item-1", "g-item-2"]
    assert len(await _entry_photos(db_session, entry["id"])) == 1


@pytest.mark.asyncio
async def test_can_still_edit_owner_editor_viewer(client, db_session):
    from app.workers.photo_imports import _can_still_edit

    owner, entry = await _owner_with_entry(
        client, db_session, "pi-cse-owner", connected=False, tier="family"
    )
    entry_id = uuid.UUID(entry["id"])
    owner_id = (await _user(db_session, "pi-cse-owner@example.com")).id
    await register_and_login(client, "pi-cse-user@example.com")
    user_id = (await _user(db_session, "pi-cse-user@example.com")).id
    assert await _can_still_edit(db_session, entry_id, owner_id) is True
    assert await _can_still_edit(db_session, entry_id, user_id) is False  # no permission

    perm = DiaryPermission(diary_id=uuid.UUID(entry["diary_id"]), user_id=user_id, role="editor")
    db_session.add(perm)
    await db_session.commit()
    assert await _can_still_edit(db_session, entry_id, user_id) is True

    # Downgraded in place: the loaded row must not hand back the old role.
    perm.role = "viewer"
    await db_session.commit()
    await db_session.refresh(perm)
    await db_session.execute(
        update(DiaryPermission).where(DiaryPermission.id == perm.id).values(role="editor")
    )
    assert await _can_still_edit(db_session, entry_id, user_id) is True
    await db_session.execute(
        update(DiaryPermission)
        .where(DiaryPermission.id == perm.id)
        .values(role="viewer")
        .execution_options(synchronize_session=False)
    )
    assert perm.role == "editor"  # the identity map is stale on purpose
    assert await _can_still_edit(db_session, entry_id, user_id) is False

    # An editor whose owner is off Family acts as a viewer.
    await db_session.execute(
        update(DiaryPermission).where(DiaryPermission.id == perm.id).values(role="editor")
    )
    assert await _can_still_edit(db_session, entry_id, user_id) is True
    await db_session.execute(
        update(User).where(User.id == owner_id).values(subscription_tier="plus")
    )
    await db_session.commit()
    assert await _can_still_edit(db_session, entry_id, user_id) is False


# ---------------------------------------------------------------------------
# Library imports: picked on the Photos page, attached to no entry (row 110)
# ---------------------------------------------------------------------------


async def _connected_user(client, db_session, prefix: str, *, tier: str = "free") -> dict:
    email = f"{prefix}@example.com"
    auth = await register_and_login(client, email)
    await db_session.execute(update(User).where(User.email == email).values(subscription_tier=tier))
    await db_session.commit()
    await _connect_photos(db_session, email)
    return auth


async def _start_library(client, auth, fake: FakeGoogle) -> dict:
    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post("/v1/photo-imports", headers=auth)
    assert r.status_code == 201, r.text
    assert queued.call_count == 1
    return r.json()


@pytest.mark.asyncio
async def test_library_import_starts_without_an_entry(client, db_session):
    auth = await _connected_user(client, db_session, "pi-lib-create")
    fake = FakeGoogle()

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post("/v1/photo-imports", headers=auth)

    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "picker_uri", "status"}
    assert body["status"] == "waiting"
    assert "ya29" not in r.text
    assert fake.max_items == [50]
    queued.assert_called_once()
    row = await _import_row(db_session, body["id"])
    assert row.entry_id is None
    assert row.status == "waiting"


@pytest.mark.asyncio
async def test_library_import_not_connected_returns_409(client, db_session):
    auth = await register_and_login(client, "pi-lib-409@example.com")
    fake = FakeGoogle()

    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post("/v1/photo-imports", headers=auth)

    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == "photos_not_connected"
    assert fake.sessions == []
    queued.assert_not_called()


@pytest.mark.asyncio
async def test_library_and_entry_import_lists_stay_apart(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-lib-apart")
    fake = FakeGoogle()
    entry_imp = await _start(client, auth, entry["id"], fake)
    library_imp = await _start_library(client, auth, fake)

    r = await client.get("/v1/photo-imports", headers=auth)
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()] == [library_imp["id"]]
    assert r.json()[0]["entry_id"] is None

    r = await client.get(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)
    assert [i["id"] for i in r.json()] == [entry_imp["id"]]


@pytest.mark.asyncio
async def test_library_import_is_private_to_its_user(client, db_session):
    auth_a = await _connected_user(client, db_session, "pi-lib-a")
    imp = await _start_library(client, auth_a, FakeGoogle())
    auth_b = await _connected_user(client, db_session, "pi-lib-b")

    r = await client.get("/v1/photo-imports", headers=auth_b)
    assert r.status_code == 200 and r.json() == []
    assert (await client.get(f"/v1/photo-imports/{imp['id']}", headers=auth_b)).status_code == 404
    r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth_b)
    assert r.status_code == 404
    r = await client.post(f"/v1/photo-imports/{imp['id']}/dismiss", headers=auth_b)
    assert r.status_code == 404
    assert (await _import_row(db_session, imp["id"])).status == "waiting"


async def _user_photos(db_session, email: str) -> list[Photo]:
    user = await _user(db_session, email)
    return list(
        (
            await db_session.execute(
                select(Photo).where(Photo.user_id == user.id, Photo.deleted_at.is_(None))
            )
        )
        .scalars()
        .all()
    )


async def _all_entry_photo_links(db_session) -> int:
    db_session.expire_all()
    return len((await db_session.execute(select(EntryPhoto))).scalars().all())


@pytest.mark.asyncio
async def test_library_import_copies_into_library_only(client, db_session):
    # Free plan: the per-entry photo limit has nothing to say about the library.
    auth = await _connected_user(client, db_session, "pi-lib-copy", tier="free")
    links_before = await _all_entry_photo_links(db_session)
    fake = FakeGoogle(
        [
            _photo(1, read_fixture("sample.jpg")),
            _video(2),
            _photo(3, jpeg_with_exif()),
            _photo(4, jpeg_with_exif(taken="2025:08:15 10:00:00")),
        ]
    )
    imp = await _start_library(client, auth, fake)

    _, location = await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "done"
    assert row.added_count == 3
    assert row.skipped_videos == 1
    assert row.over_limit == 0  # row 116: the limit is per entry, never the library
    assert row.failed_names == []
    photos = await _user_photos(db_session, "pi-lib-copy@example.com")
    assert sorted(p.external_id for p in photos) == ["g-item-1", "g-item-3", "g-item-4"]
    assert {p.source for p in photos} == {"google_photos"}
    assert await _all_entry_photo_links(db_session) == links_before
    location.assert_not_called()
    assert fake.deleted == ["sess-1"]


@pytest.mark.asyncio
async def test_library_import_counts_a_photo_already_in_the_library(client, db_session):
    auth = await _connected_user(client, db_session, "pi-lib-again")
    first = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp1 = await _start_library(client, auth, first)
    await _run_worker(imp1["id"], first)

    second = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    imp2 = await _start_library(client, auth, second)
    await _run_worker(imp2["id"], second)

    row = await _import_row(db_session, imp2["id"])
    assert row.status == "done"
    assert row.added_count == 2  # g-item-1 is in the library: picked, so it counts
    assert second.downloads == ["g-item-2"]  # but it is not copied again
    photos = await _user_photos(db_session, "pi-lib-again@example.com")
    assert sorted(p.external_id for p in photos) == ["g-item-1", "g-item-2"]


@pytest.mark.asyncio
async def test_library_import_cancel_keeps_copied_photos(client, db_session):
    auth = await _connected_user(client, db_session, "pi-lib-cancel")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    imp = await _start_library(client, auth, fake)

    async def cancel_after_first(item):
        if item.id == "g-item-2":
            r = await client.post(f"/v1/photo-imports/{imp['id']}/cancel", headers=auth)
            assert r.json()["status"] == "cancelled"

    fake.on_download = cancel_after_first
    await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "cancelled"
    photos = await _user_photos(db_session, "pi-lib-cancel@example.com")
    assert "g-item-1" in {p.external_id for p in photos}


@pytest.mark.asyncio
async def test_library_import_redelivered_copy_does_not_count_twice(client, db_session):
    # Celery acks late: a worker restarted mid-copy runs the whole copy pass again.
    auth = await _connected_user(client, db_session, "pi-lib-redeliver")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    imp = await _start_library(client, auth, fake)
    await _run_worker(imp["id"], fake)
    await db_session.execute(
        update(PhotoImport).where(PhotoImport.id == uuid.UUID(imp["id"])).values(status="copying")
    )
    await db_session.commit()

    await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert row.status == "done"
    assert row.added_count == 2
    assert sorted(fake.downloads) == ["g-item-1", "g-item-2"]  # nothing downloaded twice


# ---------------------------------------------------------------------------
# Row 113: picks already on the entry are counted apart, not "none picked"
# ---------------------------------------------------------------------------


async def _redeliver(db_session, import_id: str) -> None:
    """Celery acks late: a worker restarted mid-copy runs the whole copy pass again."""
    await db_session.execute(
        update(PhotoImport).where(PhotoImport.id == uuid.UUID(import_id)).values(status="copying")
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_pick_of_photos_already_on_the_entry_counts_them(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-already")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    first = await _start(client, auth, entry["id"], fake)
    await _run_worker(first["id"], fake)

    again = await _start(client, auth, entry["id"], fake)
    await _run_worker(again["id"], fake)

    row = await _import_row(db_session, again["id"])
    assert (row.status, row.added_count, row.already_there) == ("done", 0, 2)
    r = await client.get(f"/v1/photo-imports/{again['id']}", headers=auth)
    assert r.json()["already_there"] == 2
    assert len(await _entry_photos(db_session, entry["id"])) == 2


@pytest.mark.asyncio
async def test_mixed_pick_counts_new_and_already_there(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "pi-mixed")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    first = await _start(client, auth, entry["id"], fake)
    await _run_worker(first["id"], fake)

    fake2 = FakeGoogle(
        [_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif()), _video(3)]
    )
    again = await _start(client, auth, entry["id"], fake2)
    await _run_worker(again["id"], fake2)

    row = await _import_row(db_session, again["id"])
    assert (row.added_count, row.already_there, row.skipped_videos) == (1, 1, 1)


@pytest.mark.asyncio
async def test_redelivered_entry_copy_does_not_call_its_own_photos_already_there(
    client, db_session
):
    auth, entry = await _owner_with_entry(client, db_session, "pi-redeliver-entry")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    first = await _start(client, auth, entry["id"], fake)
    await _run_worker(first["id"], fake)

    fake2 = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    again = await _start(client, auth, entry["id"], fake2)
    await _run_worker(again["id"], fake2)
    await _redeliver(db_session, again["id"])
    await _run_worker(again["id"], fake2)

    row = await _import_row(db_session, again["id"])
    assert (row.status, row.added_count, row.already_there) == ("done", 1, 1)


@pytest.mark.asyncio
async def test_full_entry_still_counts_a_pick_already_on_it(client, db_session):
    # Free plan: one photo per entry. A full entry refuses a new pick (403), so this
    # happens with two picks of the same photo started before either copies (two tabs):
    # the first fills the entry, the second finds its photo already there.
    auth, entry = await _owner_with_entry(client, db_session, "pi-full-already", tier="free")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    first = await _start(client, auth, entry["id"], fake)
    again = await _start(client, auth, entry["id"], fake)
    await _run_worker(first["id"], fake)
    assert (await _import_row(db_session, first["id"])).added_count == 1

    await _run_worker(again["id"], fake)

    row = await _import_row(db_session, again["id"])
    assert (row.status, row.added_count, row.already_there) == ("done", 0, 1)


# ---------------------------------------------------------------------------
# The same import delivered twice: one copy at a time, and a dead one is resumed
# ---------------------------------------------------------------------------


async def test_a_copy_delivered_twice_runs_once(client, db_session):
    from app.workers.photo_imports import BUSY_RETRY_S, Requeue, run_photo_import

    auth, entry = await _owner_with_entry(client, db_session, "pi-twice")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg")), _photo(2, jpeg_with_exif())])
    imp = await _start(client, auth, entry["id"], fake)
    second: list[Requeue | None] = []

    async def deliver_again(item: PickedItem) -> None:
        if not second:
            second.append(None)  # only during the first download
            second[0] = await run_photo_import(uuid.UUID(imp["id"]))

    fake.on_download = deliver_again
    await _run_worker(imp["id"], fake)

    assert second == [Requeue(BUSY_RETRY_S)]  # it looks again later, in case the first dies
    assert fake.downloads == ["g-item-1", "g-item-2"]
    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count, row.already_there) == ("done", 2, 0)


async def test_a_copy_whose_worker_died_is_resumed(client, db_session, db_engine):
    from app.workers.photo_imports import _only_copier, run_photo_import

    auth, entry = await _owner_with_entry(client, db_session, "pi-died")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    imp = await _start(client, auth, entry["id"], fake)
    await _redeliver(db_session, imp["id"])  # "copying", as the dead worker left it
    import_id = uuid.UUID(imp["id"])

    async with _only_copier(db_session, import_id) as mine:
        assert mine
        with _google(fake):
            assert (await run_photo_import(import_id)) is not None
        assert fake.downloads == []
        # The worker is killed: the server drops its connections.
        async with db_engine.connect() as other:
            killed = await other.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_locks"
                    " WHERE locktype = 'advisory' AND pid <> pg_backend_pid()"
                )
            )
            assert killed.scalars().all() == [True]
        await _run_worker(imp["id"], fake)

    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count) == ("done", 1)


# ---------------------------------------------------------------------------
# Picks left waiting: each one asks Google every few seconds, so only the newest few do
# ---------------------------------------------------------------------------


async def test_only_the_newest_waiting_picks_keep_waiting(client, db_session):
    from app.routers.v1.photo_imports import MAX_WAITING

    auth, entry = await _owner_with_entry(client, db_session, "pi-many")
    other_auth, other_entry = await _owner_with_entry(client, db_session, "pi-many-other")
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    others = await _start(client, other_auth, other_entry["id"], fake)
    copying = await _start(client, auth, entry["id"], fake)
    await _redeliver(db_session, copying["id"])  # past waiting: left alone
    started = [
        await _start(client, auth, entry["id"], fake)
        if i % 2
        else await _start_library(client, auth, fake)
        for i in range(MAX_WAITING + 2)
    ]

    statuses = [(await _import_row(db_session, imp["id"])).status for imp in started]
    assert statuses == ["expired"] * 2 + ["waiting"] * MAX_WAITING
    assert (await _import_row(db_session, copying["id"])).status == "copying"
    assert (await _import_row(db_session, others["id"])).status == "waiting"

    # The replaced pick's own next run stops, and closes its session at Google.
    countdowns, _ = await _run_worker(started[0]["id"], fake)
    assert countdowns == []
    assert len(fake.deleted) == 1
