"""`manage.py users set-tier`: moves a user between plans and rejects old tier names."""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from click.testing import CliRunner
from sqlalchemy.orm import Session

from app.models import User

MANAGE = Path(__file__).resolve().parents[4] / "scripts" / "manage.py"


@pytest.fixture
def manage(sync_engine, monkeypatch):
    spec = importlib.util.spec_from_file_location("manage_cli", MANAGE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["manage_cli"] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_make_session", lambda: Session(sync_engine))
    # Never load the developer's apps/api/.env into the test process.
    monkeypatch.setattr(module, "API_ENV_FILE", Path("/nonexistent/apps/api/.env"))
    return module


def _make_user(sync_engine, email: str) -> None:
    with Session(sync_engine) as db:
        db.add(User(id=uuid.uuid4(), email=email))
        db.commit()


def _tier(sync_engine, email: str) -> str:
    with sync_engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT subscription_tier FROM users WHERE email = :e"), {"e": email}
        ).scalar_one()


def test_set_tier_plus_updates_the_row(manage, sync_engine) -> None:
    _make_user(sync_engine, "cli-plus@example.com")
    result = CliRunner().invoke(
        manage.cli, ["users", "set-tier", "--email", "cli-plus@example.com", "--tier", "plus"]
    )
    assert result.exit_code == 0, result.output
    assert "free → plus" in result.output
    assert _tier(sync_engine, "cli-plus@example.com") == "plus"


def test_set_tier_rejects_old_tier_name(manage, sync_engine) -> None:
    _make_user(sync_engine, "cli-old@example.com")
    result = CliRunner().invoke(
        manage.cli, ["users", "set-tier", "--email", "cli-old@example.com", "--tier", "tier1"]
    )
    assert result.exit_code != 0
    assert "Invalid value" in result.output
    assert _tier(sync_engine, "cli-old@example.com") == "free"


def test_database_url_comes_from_the_environment_first(manage, monkeypatch) -> None:
    # On the NUC, admin.sh runs inside the API container, where the URL is in the
    # environment (from app.env) and there is no apps/api/.env next to manage.py.
    monkeypatch.setenv("DATABASE_URL_SYNC", "postgresql://u:p@postgres:5432/perfectday")
    assert manage._load_database_url() == "postgresql://u:p@postgres:5432/perfectday"


def test_database_url_falls_back_to_the_env_file(manage, monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("DATABASE_URL_SYNC", raising=False)
    (tmp_path / "apps" / "api").mkdir(parents=True)
    (tmp_path / "apps" / "api" / ".env").write_text(
        'OTHER=1\nDATABASE_URL_SYNC="postgresql://u:p@localhost:5432/dev"\n'
    )
    monkeypatch.setattr(manage, "REPO_ROOT", tmp_path)
    assert manage._load_database_url() == "postgresql://u:p@localhost:5432/dev"


# --- users purge-smoke: removes every account the smoke test creates -------------

SMOKE_EMAILS = ["smoke+1794928379@example.com", "smoke2+1794928379@example.com"]
LOOK_ALIKES = [
    "smoke@example.com",
    "smoke+@example.com",
    "smoke+12a@example.com",
    "smoke+1@example.org",
    "xsmoke+1@example.com",
    "smoke+1@example.com.evil.test",
    "smoke3+1@example.com",
]


def _emails(sync_engine) -> set[str]:
    with sync_engine.connect() as conn:
        return set(conn.execute(sa.text("SELECT email FROM users")).scalars())


def _make_smoke_user_with_a_diary(sync_engine, email: str) -> None:
    # Mirrors what scripts/smoke-test.sh leaves behind: a diary (with its scan job)
    # and an entry, so the delete has to cascade through them.
    from datetime import date

    from app.models import Diary, Entry, ScanJob

    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email=email)
        db.add(user)
        db.flush()
        diary = Diary(
            id=uuid.uuid4(),
            owner_user_id=user.id,
            name="Smoke Test Diary",
            slug=f"smoke-{uuid.uuid4().hex[:6]}",
            timezone="UTC",
        )
        db.add(diary)
        db.flush()
        db.add(ScanJob(diary_id=diary.id))
        db.add(
            Entry(
                id=uuid.uuid4(),
                diary_id=diary.id,
                entry_date=date(2026, 11, 17),
                title="Smoke Entry",
                body_markdown="Hello world.",
                status="draft",
                created_by="manual",
                body_source="user",
            )
        )
        db.commit()


def test_purge_smoke_deletes_every_smoke_account_and_its_data(manage, sync_engine) -> None:
    for email in SMOKE_EMAILS:
        _make_smoke_user_with_a_diary(sync_engine, email)
    _make_smoke_user_with_a_diary(sync_engine, "smoke+1700000000@example.com")  # an old, failed run

    result = CliRunner().invoke(manage.cli, ["users", "purge-smoke"])

    assert result.exit_code == 0, result.output
    assert "Deleted 3 smoke-test user(s)" in result.output
    remaining = _emails(sync_engine)
    assert not remaining & {*SMOKE_EMAILS, "smoke+1700000000@example.com"}
    with sync_engine.connect() as conn:
        assert conn.execute(
            sa.text("SELECT count(*) FROM diaries WHERE name = 'Smoke Test Diary'")
        ).scalar_one() == 0


def test_purge_smoke_keeps_look_alike_accounts(manage, sync_engine) -> None:
    for email in LOOK_ALIKES:
        _make_user(sync_engine, email)
    _make_user(sync_engine, SMOKE_EMAILS[0])

    result = CliRunner().invoke(manage.cli, ["users", "purge-smoke"])

    assert result.exit_code == 0, result.output
    remaining = _emails(sync_engine)
    assert set(LOOK_ALIKES) <= remaining
    assert SMOKE_EMAILS[0] not in remaining


def test_purge_smoke_with_nothing_to_delete_succeeds(manage, sync_engine) -> None:
    result = CliRunner().invoke(manage.cli, ["users", "purge-smoke"])
    assert result.exit_code == 0, result.output
    assert "Deleted 0 smoke-test user(s)" in result.output


def test_purge_smoke_never_asks_for_confirmation(manage, sync_engine, monkeypatch) -> None:
    # It runs unattended at the end of every smoke test, including inside a deploy.
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("purge-smoke prompted"))
    _make_user(sync_engine, SMOKE_EMAILS[1])
    result = CliRunner().invoke(manage.cli, ["users", "purge-smoke"])
    assert result.exit_code == 0, result.output


# ---------------------------------------------------------------------------
# Row 51: --hard deletes clean storage the way the app does
# ---------------------------------------------------------------------------


@pytest.fixture
def app_storage(db_url, s3_server, s3_endpoint, s3_client, photos_bucket, monkeypatch):
    """Point the app's async engine and storage at the test containers, as app.env does."""
    import app.core.database as db_module
    import app.core.dependencies as deps
    from app.core.config import get_settings

    cfg = s3_server.get_config()
    for name, value in {
        "DATABASE_URL": db_url,
        "S3_ENDPOINT_URL": s3_endpoint,
        "S3_ACCESS_KEY": cfg["access_key"],
        "S3_SECRET_KEY": cfg["secret_key"],
        "S3_BUCKET_PHOTOS": photos_bucket,
        "S3_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    db_module._engine = None
    db_module._session_factory = None
    deps._s3_client = s3_client
    yield s3_client, photos_bucket
    db_module._engine = None
    db_module._session_factory = None
    deps._s3_client = None
    get_settings.cache_clear()


def _keys(s3, bucket: str, prefix: str) -> list[str]:
    return [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])]


def _store_photo(db: Session, s3, bucket: str, user_id: uuid.UUID):
    from datetime import UTC, datetime

    from app.core.photo_crypto import generate_dek, wrap_dek
    from app.models import Photo

    pid = uuid.uuid4()
    photo = Photo(
        id=pid,
        user_id=user_id,
        s3_key=f"{user_id}/{pid}.enc",
        thumbnail_s3_key=f"{user_id}/{pid}_thumb.enc",
        mime_type="image/jpeg",
        bytes=1,
        finalized_at=datetime.now(tz=UTC),
        dek_ciphertext=wrap_dek(generate_dek(), user_id),
        source="upload",
    )
    db.add(photo)
    for key in (photo.s3_key, photo.thumbnail_s3_key):
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")
    return photo


def _diary_with_entry(db: Session, user_id: uuid.UUID):
    from datetime import date

    from app.models import Diary, Entry, ScanJob

    diary = Diary(
        id=uuid.uuid4(),
        owner_user_id=user_id,
        name="D",
        slug=f"d-{uuid.uuid4().hex[:6]}",
        timezone="UTC",
    )
    db.add(diary)
    db.flush()
    db.add(ScanJob(diary_id=diary.id))
    entry = Entry(
        id=uuid.uuid4(),
        diary_id=diary.id,
        entry_date=date(2026, 11, 20),
        status="draft",
        created_by="manual",
    )
    db.add(entry)
    db.flush()
    return diary, entry


def test_cli_hard_delete_active_user_scrubs_storage(manage, sync_engine, app_storage) -> None:
    from datetime import UTC, datetime, timedelta
    from unittest.mock import AsyncMock, patch

    import httpx

    from app.core.security import encrypt_oauth_token
    from app.models import EntryPhoto, OAuthToken
    from app.services.google_revoke import GOOGLE_REVOKE_URL

    s3, bucket = app_storage
    email = "cli-hard@example.com"
    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email=email)
        db.add(user)
        db.flush()
        _, entry = _diary_with_entry(db, user.id)
        photo = _store_photo(db, s3, bucket, user.id)
        db.flush()
        db.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
        _store_photo(db, s3, bucket, user.id)  # in the library, on no entry
        s3.put_object(Bucket=bucket, Key=f"{user.id}/avatar/a.enc", Body=b"x")
        db.add(
            OAuthToken(
                user_id=user.id,
                provider="google",
                access_token_ciphertext=encrypt_oauth_token("access-1"),
                refresh_token_ciphertext=encrypt_oauth_token("refresh-1"),
                scopes_granted=["calendar.readonly"],
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
        )
        db.commit()
        user_id = user.id
    assert len(_keys(s3, bucket, f"{user_id}/")) == 5

    post = AsyncMock(return_value=httpx.Response(200, json={}))
    with patch("httpx.AsyncClient.post", post):
        result = CliRunner().invoke(
            manage.cli, ["users", "delete", "--email", email, "--hard"], input="yes\n"
        )

    assert result.exit_code == 0, result.output
    assert email not in _emails(sync_engine)
    assert _keys(s3, bucket, f"{user_id}/") == []
    assert [c.kwargs["data"] for c in post.await_args_list if c.args[0] == GOOGLE_REVOKE_URL] == [
        {"token": "refresh-1"}
    ]


def test_cli_hard_delete_diary_keeps_shared_photo(manage, sync_engine, app_storage) -> None:
    from app.models import EntryPhoto, Photo

    s3, bucket = app_storage
    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email="cli-diary@example.com")
        db.add(user)
        db.flush()
        diary_1, entry_1 = _diary_with_entry(db, user.id)
        _, entry_2 = _diary_with_entry(db, user.id)
        only_here = _store_photo(db, s3, bucket, user.id)
        shared = _store_photo(db, s3, bucket, user.id)
        db.flush()
        db.add_all(
            [
                EntryPhoto(entry_id=entry_1.id, photo_id=only_here.id),
                EntryPhoto(entry_id=entry_1.id, photo_id=shared.id),
                EntryPhoto(entry_id=entry_2.id, photo_id=shared.id),
            ]
        )
        db.commit()
        diary_id, only_id, shared_id = diary_1.id, only_here.id, shared.id
        only_keys = [only_here.s3_key, only_here.thumbnail_s3_key]
        shared_keys = [shared.s3_key, shared.thumbnail_s3_key]

    result = CliRunner().invoke(
        manage.cli, ["diaries", "delete", "--diary-id", str(diary_id), "--hard"], input="yes\n"
    )

    assert result.exit_code == 0, result.output
    with Session(sync_engine) as db:
        assert db.get(Photo, only_id) is None
        assert db.get(Photo, shared_id) is not None
    for key in only_keys:
        assert _keys(s3, bucket, key) == []
    for key in shared_keys:
        assert _keys(s3, bucket, key) == [key]


def test_cli_hard_delete_entry_keeps_library_photo(manage, sync_engine, app_storage) -> None:
    from app.models import EntryPhoto, Photo

    s3, bucket = app_storage
    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email="cli-entry@example.com")
        db.add(user)
        db.flush()
        _, entry = _diary_with_entry(db, user.id)
        photo = _store_photo(db, s3, bucket, user.id)
        db.flush()
        db.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
        db.commit()
        entry_id, photo_id, key = entry.id, photo.id, photo.s3_key

    result = CliRunner().invoke(
        manage.cli, ["entries", "delete", "--entry-id", str(entry_id), "--hard"], input="yes\n"
    )

    assert result.exit_code == 0, result.output
    with Session(sync_engine) as db:
        assert db.get(Photo, photo_id) is not None
    assert _keys(s3, bucket, key) == [key]


def test_cli_hard_delete_with_storage_down_leaves_it_due(manage, sync_engine, app_storage) -> None:
    """Storage fails: the command says so, and the account is left for the hourly job."""
    from unittest.mock import patch

    from botocore.exceptions import ClientError

    from app.core.dependencies import get_s3

    s3, bucket = app_storage
    email = "cli-hard-down@example.com"
    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email=email)
        db.add(user)
        db.commit()
        user_id = user.id
    s3.put_object(Bucket=bucket, Key=f"{user_id}/avatar/a.enc", Body=b"x")

    down = ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "down"}}, "Delete")
    with patch.object(get_s3(), "delete_objects", side_effect=down):
        result = CliRunner().invoke(
            manage.cli, ["users", "delete", "--email", email, "--hard"], input="yes\n"
        )

    assert result.exit_code != 0
    assert "hourly job will finish it" in result.output
    with Session(sync_engine) as db:
        row = db.get(User, user_id)
        assert row is not None and row.deleted_at is not None and row.hard_delete_after is not None


def test_cli_loads_the_api_env_file_without_overriding(manage, tmp_path, monkeypatch) -> None:
    """Final review, Important 2: on the dev PC the app's settings come from apps/api/.env.

    admin.sh runs from the repo root, whose .env is the web app's, so the app's own
    get_settings() found nothing and every --hard delete failed half-way.
    """
    import os

    env = tmp_path / ".env"
    env.write_text(
        "# comment\n"
        "DATABASE_URL=postgresql+asyncpg://from-file\n"
        "PD_TEST_QUOTED='quoted'\n"
        'PD_TEST_DOUBLE="double"\n'
        "ALREADY_SET=from-file\n"
        "\n"
        "NOT A SETTING\n"
    )
    for name in ("DATABASE_URL", "PD_TEST_QUOTED", "PD_TEST_DOUBLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALREADY_SET", "from-environment")

    manage._load_api_env(env)

    assert os.environ.pop("DATABASE_URL") == "postgresql+asyncpg://from-file"
    assert os.environ.pop("PD_TEST_QUOTED") == "quoted"
    assert os.environ.pop("PD_TEST_DOUBLE") == "double"
    assert os.environ["ALREADY_SET"] == "from-environment"  # the container's app.env wins


def test_cli_without_an_api_env_file_changes_nothing(manage, tmp_path, monkeypatch) -> None:
    import os

    before = dict(os.environ)
    manage._load_api_env(tmp_path / "missing.env")
    assert dict(os.environ) == before


def test_cli_commands_load_the_api_env_file(manage, sync_engine, tmp_path, monkeypatch) -> None:
    import os

    env = tmp_path / ".env"
    env.write_text("PD_TEST_ONLY_SETTING=loaded\n")
    monkeypatch.delenv("PD_TEST_ONLY_SETTING", raising=False)
    monkeypatch.setattr(manage, "API_ENV_FILE", env)

    result = CliRunner().invoke(manage.cli, ["users", "list"])

    assert result.exit_code == 0, result.output
    assert os.environ.pop("PD_TEST_ONLY_SETTING") == "loaded"


def test_purge_smoke_output_unchanged(manage, sync_engine) -> None:
    _make_user(sync_engine, "smoke+1700000000@example.com")
    _make_user(sync_engine, "smoke2+1700000000@example.com")
    result = CliRunner().invoke(manage.cli, ["users", "purge-smoke"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "Deleted 2 smoke-test user(s)."


# Row 62: users make-admin, a new admin account from a hidden prompt


def _fake_getpass(monkeypatch, manage, answers: list[str]) -> None:
    queue = list(answers)
    monkeypatch.setattr(manage.getpass, "getpass", lambda prompt="": queue.pop(0))


def test_make_admin_creates_admin_account(manage, sync_engine, monkeypatch) -> None:
    from app.core.security import verify_password

    _fake_getpass(monkeypatch, manage, ["correct horse battery", "correct horse battery"])
    result = CliRunner().invoke(manage.cli, ["users", "make-admin", "--email", "op@example.com"])
    assert result.exit_code == 0, result.output
    assert "Created admin op@example.com" in result.output
    with Session(sync_engine) as db:
        u = db.query(User).filter(User.email == "op@example.com").one()
        assert u.is_admin is True
        assert u.subscription_tier == "free"
        assert verify_password("correct horse battery", u.password_hash)


def test_make_admin_refuses_existing_email(manage, sync_engine, monkeypatch) -> None:
    from app.core.security import hash_password

    with Session(sync_engine) as db:
        db.add(User(id=uuid.uuid4(), email="mum@example.com", password_hash=hash_password("x" * 9)))
        db.commit()
    with Session(sync_engine) as db:
        before = db.query(User).filter(User.email == "mum@example.com").one().password_hash
    _fake_getpass(monkeypatch, manage, ["correct horse battery", "correct horse battery"])
    result = CliRunner().invoke(manage.cli, ["users", "make-admin", "--email", "mum@example.com"])
    assert result.exit_code != 0
    assert "already exists" in result.output
    with Session(sync_engine) as db:
        u = db.query(User).filter(User.email == "mum@example.com").one()
        assert u.password_hash == before
        assert u.is_admin is False


def test_make_admin_refuses_short_password(manage, sync_engine, monkeypatch) -> None:
    _fake_getpass(monkeypatch, manage, ["a" * 11, "a" * 11])
    result = CliRunner().invoke(manage.cli, ["users", "make-admin", "--email", "op@example.com"])
    assert result.exit_code != 0
    assert "Password must be at least 12 characters." in result.output
    with Session(sync_engine) as db:
        assert db.query(User).count() == 0


def test_make_admin_refuses_mismatch(manage, sync_engine, monkeypatch) -> None:
    _fake_getpass(monkeypatch, manage, ["a" * 12, "b" * 12])
    result = CliRunner().invoke(manage.cli, ["users", "make-admin", "--email", "op@example.com"])
    assert result.exit_code != 0
    assert "Passwords do not match." in result.output
    with Session(sync_engine) as db:
        assert db.query(User).count() == 0


def test_make_admin_has_no_password_option(manage) -> None:
    result = CliRunner().invoke(
        manage.cli, ["users", "make-admin", "--email", "op@example.com", "--password", "x"]
    )
    assert result.exit_code == 2


# --- trash erase: the dry run before the first nightly run ------------------------


def test_trash_erase_dry_run_counts_and_erases_nothing(manage, sync_engine, app_storage) -> None:
    from datetime import UTC, date, datetime, timedelta

    from app.models import Diary, Entry

    with Session(sync_engine) as db:
        user = User(id=uuid.uuid4(), email="cli-trash@example.com")
        diary = Diary(owner_user_id=user.id, name="Secret name", slug="d", timezone="UTC")
        db.add(user)
        db.flush()
        db.add(diary)
        db.flush()
        entry = Entry(
            diary_id=diary.id,
            entry_date=date(2026, 1, 1),
            created_by="manual",
            deleted_at=datetime.now(tz=UTC) - timedelta(days=5),
        )
        db.add(entry)
        db.commit()

    now = CliRunner().invoke(manage.cli, ["trash", "erase", "--dry-run"])
    assert now.exit_code == 0, now.output
    assert "entries: due=0, erased=0, skipped=0, failed=0, held=0, waiting=1" in now.output
    assert "photos: due=0" in now.output
    assert "Secret name" not in now.output

    refused = CliRunner().invoke(manage.cli, ["trash", "erase", "--days-ahead", "40"])
    assert refused.exit_code != 0
    unsaid = CliRunner().invoke(manage.cli, ["trash", "erase"], input="no\n")
    assert "Aborted" in unsaid.output
    with sync_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM entries")).scalar_one() == 1


# --- users create --password-stdin: the password never reaches the command line (row 135) --


def test_users_create_reads_the_password_from_stdin(manage, sync_engine) -> None:
    from app.core.security import verify_password

    result = CliRunner().invoke(
        manage.cli,
        ["users", "create", "--email", "stdin@example.com", "--password-stdin"],
        input="pw-from-stdin-123\n",
    )
    assert result.exit_code == 0, result.output
    assert "pw-from-stdin-123" not in result.output
    with sync_engine.connect() as conn:
        hashed = conn.execute(
            sa.text("SELECT password_hash FROM users WHERE email = 'stdin@example.com'")
        ).scalar_one()
    assert verify_password("pw-from-stdin-123", hashed)


@pytest.mark.parametrize(
    "args",
    [
        ["--password", "x-password-123", "--password-stdin"],
        [],
    ],
    ids=["both", "neither"],
)
def test_users_create_needs_exactly_one_password_option(manage, args) -> None:
    result = CliRunner().invoke(
        manage.cli, ["users", "create", "--email", "one@example.com", *args], input="pw\n"
    )
    assert result.exit_code != 0
    assert "--password" in result.output and "--password-stdin" in result.output


# --- deletions (row 67): the commands restore.sh and drill.sh run, one after another ----


def test_deletions_from_the_list_to_a_finished_restore(
    manage, sync_engine, app_storage, monkeypatch
) -> None:
    from app.models import AdminStatus

    email = "cli-row67@example.com"
    _make_user(sync_engine, email)
    with sync_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE users SET deleted_at = now(), hard_delete_after = now() + interval '7 days'"
                " WHERE email = :e"
            ),
            {"e": email},
        )

        for hashed in ("first", "second"):
            conn.execute(
                sa.text("UPDATE users SET password_hash = :h WHERE email = :e"),
                {"h": hashed, "e": email},
            )

    def run(*args: str, files: bytes = b""):
        return CliRunner().invoke(manage.cli, ["deletions", *args], input=files)

    exported = run("export")
    assert exported.exit_code == 0, exported.output
    # Row 141: and that the password was changed.
    assert json.loads(exported.stderr) == {"records": 2}
    assert email.encode() not in exported.stdout_bytes
    assert b"password" in exported.stdout_bytes and b"second" not in exported.stdout_bytes

    # What deletions_stream (scripts/nuc/lib/deletions.sh) sends, a damaged file among them.
    files = b"\n#file good.jsonl.age\n" + exported.stdout_bytes + b"\n#file cut.jsonl.age\n"
    checked = run("check", files=files)
    assert checked.exit_code == 0, checked.output
    said = json.loads(checked.stdout)
    assert (said["good"], said["bad"], said["records"]) == (1, 1, 2)
    assert said["newest"].endswith("Z")
    assert "cut.jsonl.age" in checked.stderr
    assert run("check").exit_code == 1

    # The restored night: they had not deleted it yet, and the list has nothing of that.
    with sync_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE users SET deleted_at = NULL, hard_delete_after = NULL WHERE email = :e"
            ),
            {"e": email},
        )
        conn.execute(sa.text("DELETE FROM deletion_records"))
        conn.execute(sa.text("DELETE FROM taken_back_records"))

    plan = run("plan", "--after-restore", files=files)
    assert plan.exit_code == 0, plan.output
    assert email in plan.stderr and email not in plan.stdout
    assert json.loads(plan.stdout)["passwords ended"] == 1
    kept = run("plan", "--after-restore", "--keep", "password", files=files)
    assert kept.exit_code == 0 and "passwords ended" not in kept.stdout, kept.output
    assert run("plan", "--after-restore", "--keep", "pasword", files=files).exit_code == 1
    assert run("apply", "--after-restore", files=files).exit_code != 0  # which night?
    applied = run("apply", "--after-restore", "--night", "2026-12-22", files=files)
    assert applied.exit_code == 0, applied.output
    assert json.loads(applied.stdout) == {"repeated": 2, "held": 0}
    with Session(sync_engine) as db:
        assert db.scalar(sa.select(User.deleted_at).where(User.email == email)) is not None
        restore = db.get(AdminStatus, "last_restore")
        assert restore is not None and restore.value["night"] == "2026-12-22"
    finished = run("finish")
    assert finished.exit_code == 0, finished.output
    assert run("held").stdout == "None.\n"

    monkeypatch.delenv("PD_DRILL", raising=False)
    assert run("rehearse").exit_code == 1  # only on the drill's throwaway copy
    monkeypatch.setenv("PD_DRILL", "1")
    rehearsed = run("rehearse")
    assert rehearsed.exit_code == 0, rehearsed.output


def test_cli_delete_gives_the_account_seven_days(manage, sync_engine) -> None:
    """Row 142, and a second run is refused."""
    _make_user(sync_engine, "seven@example.com")
    args = ["users", "delete", "--email", "seven@example.com"]
    first = CliRunner().invoke(manage.cli, args, input="yes\n")
    assert first.exit_code == 0, first.output
    assert "erased after 7 days" in first.output
    with Session(sync_engine) as db:
        user = db.scalars(sa.select(User).where(User.email == "seven@example.com")).one()
        assert (user.hard_delete_after - user.deleted_at).days == 7 and user.deleted_by_admin
    second = CliRunner().invoke(manage.cli, args, input="yes\n")
    assert second.exit_code != 0 and "already deleted" in second.output
