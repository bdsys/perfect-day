#!/usr/bin/env python3
"""Admin CLI for Perfect Day — local dev use only.

Run via: ./scripts/admin.sh <command> [options]
"""
from __future__ import annotations

import getpass
import json
import os
import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import click
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Allow importing from apps/api when run directly
REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from app.models import Diary, Entry, User  # noqa: E402
from app.services import admin_ops  # noqa: E402

# ---------------------------------------------------------------------------
# DB session
# ---------------------------------------------------------------------------

def _load_database_url() -> str:
    """DATABASE_URL_SYNC from the environment, else from apps/api/.env (quotes stripped).

    The environment comes first: inside the API container (how admin.sh runs on the NUC)
    the URL is set from app.env and there is no apps/api/.env next to this file.
    """
    from_env = os.environ.get("DATABASE_URL_SYNC", "").strip()
    if from_env:
        return from_env
    env_file = REPO_ROOT / "apps" / "api" / ".env"
    if not env_file.exists():
        raise click.ClickException(f".env not found at {env_file}. Run `make bootstrap` first.")
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("DATABASE_URL_SYNC="):
            value = line.split("=", 1)[1].strip()
            # Strip optional surrounding quotes
            if (value.startswith('"') and value.endswith('"')) or (
                value.startswith("'") and value.endswith("'")
            ):
                value = value[1:-1]
            return value
    raise click.ClickException("DATABASE_URL_SYNC not found in apps/api/.env")


def _make_session() -> Session:
    url = _load_database_url()
    engine = create_engine(url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return factory()


API_ENV_FILE = REPO_ROOT / "apps" / "api" / ".env"


def _load_api_env(env_file: Path) -> None:
    """Fill in settings the environment lacks from apps/api/.env (quotes stripped).

    The app's get_settings() reads .env from the working directory, and admin.sh runs
    from the repo root, whose .env is the web app's. Without this every command that
    runs the app's own code (the --hard deletes) failed on the dev PC. Inside the API
    container (production) app.env is already in the environment and wins.
    """
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key.isidentifier():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _run_app_hard_delete(what: str, run) -> None:
    """Run the app's own hard delete (apps/api/app/workers/hard_delete.py) to the end.

    The row is already marked due, so if storage fails part-way the hourly job in the
    worker finishes it. Row 51: the database cascade alone left the photos in storage.
    """
    from app.services.admin_ops import run_hard_delete

    try:
        run_hard_delete(run)
    except Exception as e:
        raise click.ClickException(
            f"The {what} is marked for deletion, but removing it failed "
            f"({type(e).__name__}). The worker's hourly job will finish it; "
            "check the worker log."
        ) from e


def _confirm_destructive(message: str) -> None:
    click.echo(message)
    answer = input('Type "yes" to confirm: ').strip()
    if answer != "yes":
        click.echo("Aborted.")
        raise SystemExit(0)


def _parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise click.ClickException(f"Invalid UUID: {value!r}")


def _ops(fn, *args, **kwargs):
    """Call an admin_ops function, turning its refusals into the CLI's error output."""
    try:
        return fn(*args, **kwargs)
    except admin_ops.AdminOpsError as e:
        raise click.ClickException(str(e)) from e


# ---------------------------------------------------------------------------
# CLI root
# ---------------------------------------------------------------------------

@click.group()
def cli() -> None:
    """Perfect Day admin CLI — local dev use only."""
    _load_api_env(API_ENV_FILE)


# ---------------------------------------------------------------------------
# users
# ---------------------------------------------------------------------------

@cli.group()
def users() -> None:
    """Manage users."""


@users.command("list")
def users_list() -> None:
    """List all users."""
    with _make_session() as db:
        rows = db.query(User).order_by(User.created_at).all()
    if not rows:
        click.echo("No users found.")
        return
    click.echo(f"{'ID':<38}  {'EMAIL':<40}  {'TIER':<8}  {'ADMIN':<5}  {'DELETED'}")
    click.echo("-" * 110)
    for u in rows:
        deleted = u.deleted_at.strftime("%Y-%m-%d") if u.deleted_at else ""
        click.echo(
            f"{str(u.id):<38}  {u.email:<40}  {u.subscription_tier:<8}  "
            f"{str(u.is_admin):<5}  {deleted}"
        )


@users.command("create")
@click.option("--email", required=True, help="User email address.")
@click.option("--password", default=None, help="Plain-text password (will be hashed).")
@click.option("--password-stdin", "password_stdin", is_flag=True, default=False,
              help="Read the password from the first line of stdin instead (row 135), so it "
              "never reaches the command line or shell history.")
@click.option("--tier", default="free", show_default=True,
              type=click.Choice(["free", "plus", "family"]), help="Subscription tier.")
@click.option("--admin", is_flag=True, default=False, help="Grant admin flag.")
def users_create(
    email: str, password: str | None, password_stdin: bool, tier: str, admin: bool
) -> None:
    """Create a new user with email/password auth."""
    if (password is None) == (not password_stdin):
        raise click.UsageError("Give exactly one of --password or --password-stdin.")
    if password_stdin:
        password = sys.stdin.readline().rstrip("\n")
        if not password:
            raise click.UsageError("--password-stdin read an empty line.")
    assert password is not None
    with _make_session() as db:
        user = _ops(
            admin_ops.create_user, db, email=email, password=password, tier=tier, is_admin=admin
        )
        db.commit()
        db.refresh(user)
    click.echo(f"Created user {user.email} (id={user.id}, tier={user.subscription_tier}).")


ADMIN_PASSWORD_MIN = 12


@users.command("make-admin")
@click.option("--email", required=True, help="Email for the new admin account.")
def users_make_admin(email: str) -> None:
    """Create a NEW admin account for the admin panel (tracker row 62).

    Never changes an existing account: a family account's password stays theirs. The
    password is asked twice at a hidden prompt, so it never reaches the command line or
    shell history.
    """
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise click.ClickException("Passwords do not match.")
    if len(password) < ADMIN_PASSWORD_MIN:
        raise click.ClickException(
            f"Password must be at least {ADMIN_PASSWORD_MIN} characters."
        )
    with _make_session() as db:
        user = _ops(
            admin_ops.create_user, db, email=email, password=password, tier="free", is_admin=True
        )
        db.commit()
        db.refresh(user)
    click.echo(
        f"Created admin {user.email} (id={user.id}). Sign in at http://<NUC address>:8081."
    )


@users.command("delete")
@click.option("--email", required=True, help="Email of user to delete.")
@click.option("--hard", is_flag=True, default=False,
              help="Permanently delete the account, its photos in storage, and Google access. "
                   "Default: close it now, erase it after 7 days.")
def users_delete(email: str, hard: bool) -> None:
    """Delete a user. By default the account closes now and is erased after 7 days."""
    with _make_session() as db:
        user = _ops(admin_ops.find_user, db, email)
        summary = admin_ops.user_summary(db, user)
        diary_count, entry_count = summary.diaries, summary.entries
        if hard:
            _confirm_destructive(
                f"\n⚠  HARD DELETE: This will PERMANENTLY remove user "
                f"{user.email} (id={user.id}).\n"
                f"Also removed: {diary_count} diary/diaries, {entry_count} entry/entries,\n"
                f"every stored photo and the avatar, and all related rows; "
                f"Google access is revoked.\nThis cannot be undone."
            )
            hard_user_id = admin_ops.mark_user_for_hard_delete(db, user, datetime.now(UTC))
        else:
            _confirm_destructive(
                f"\nThis will soft-delete user {user.email} (id={user.id}) and cascade to:\n"
                f"  {diary_count} diary/diaries\n"
                f"  {entry_count} entry/entries\n"
                f"The account closes now and is erased after 7 days, photos included."
            )
            _ops(admin_ops.soft_delete_user, db, user, datetime.now(UTC))
        db.commit()
    if hard:
        from app.workers.hard_delete import hard_delete_user_now

        # Waits for a running hourly pass: two deletions side by side can lose a
        # photo handed from one account to the other (workers/handover.py).
        _run_app_hard_delete("user", lambda: hard_delete_user_now(hard_user_id))
    click.echo(f"{'Hard-deleted' if hard else 'Soft-deleted'} user {email}.")


@users.command("purge-smoke")
def users_purge_smoke() -> None:
    """Permanently delete every smoke-test account (no prompt; the smoke test runs it)."""
    with _make_session() as db:
        total, full = admin_ops.purge_smoke(db)
    if full:
        from app.workers.hard_delete import hard_delete_user_now

        for uid in full:
            _run_app_hard_delete("user", lambda uid=uid: hard_delete_user_now(uid))
    click.echo(f"Deleted {total} smoke-test user(s).")


@users.command("set-tier")
@click.option("--email", required=True, help="Email of the user.")
@click.option("--tier", required=True, type=click.Choice(["free", "plus", "family"]),
              help="New subscription tier.")
def users_set_tier(email: str, tier: str) -> None:
    """Change a user's subscription tier."""
    with _make_session() as db:
        user = _ops(admin_ops.find_user, db, email)
        old_tier = admin_ops.set_tier(db, user, tier)
        db.commit()
    click.echo(f"Updated {email}: {old_tier} → {tier}.")


# ---------------------------------------------------------------------------
# diaries
# ---------------------------------------------------------------------------

@cli.group()
def diaries() -> None:
    """Manage diaries."""


@diaries.command("list")
@click.option("--email", required=True, help="Owner's email address.")
def diaries_list(email: str) -> None:
    """List all diaries owned by a user."""
    with _make_session() as db:
        user = _ops(admin_ops.find_user, db, email)
        rows = (
            db.query(Diary)
            .filter(Diary.owner_user_id == user.id)
            .order_by(Diary.created_at)
            .all()
        )
    if not rows:
        click.echo(f"No diaries found for {email}.")
        return
    click.echo(f"{'ID':<38}  {'NAME':<30}  {'SLUG':<20}  {'DELETED'}")
    click.echo("-" * 100)
    for d in rows:
        deleted = d.deleted_at.strftime("%Y-%m-%d") if d.deleted_at else ""
        click.echo(f"{str(d.id):<38}  {d.name:<30}  {d.slug:<20}  {deleted}")


@diaries.command("create")
@click.option("--email", required=True, help="Owner's email address.")
@click.option("--name", required=True, help="Display name for the diary.")
@click.option("--timezone", "tz", default="UTC", show_default=True,
              help="Diary timezone (e.g. America/New_York).")
def diaries_create(email: str, name: str, tz: str) -> None:
    """Create a new diary for a user (also creates 1:1 scan_job row)."""
    with _make_session() as db:
        user = _ops(admin_ops.find_user, db, email)
        diary = admin_ops.create_diary(db, user, name, tz)
        db.commit()
        db.refresh(diary)
    click.echo(f"Created diary {diary.name!r} (id={diary.id}, slug={diary.slug}).")


@diaries.command("delete")
@click.option("--diary-id", required=True, help="UUID of the diary to delete.")
@click.option("--hard", is_flag=True, default=False,
              help="Permanently delete the diary and the photos only it uses, storage "
                   "included. Default is soft delete.")
def diaries_delete(diary_id: str, hard: bool) -> None:
    """Delete a diary. Soft by default (sets deleted_at and cascades to entries)."""
    with _make_session() as db:
        did = _parse_uuid(diary_id)
        diary = _ops(admin_ops.find_diary, db, did)
        entry_count = admin_ops.diary_summary(db, diary).entries
        if hard:
            _confirm_destructive(
                f"\n⚠  HARD DELETE: This will PERMANENTLY remove diary "
                f"{diary.name!r} (id={diary.id}).\n"
                f"Also removed: {entry_count} entry/entries, the photos no other diary "
                f"uses (from storage too), scan state and permissions.\nThis cannot be undone."
            )
            admin_ops.mark_diary_for_hard_delete(db, diary, datetime.now(UTC))
        else:
            _confirm_destructive(
                f"\nThis will soft-delete diary {diary.name!r} (id={diary.id}) and "
                f"{entry_count} entry/entries.\nAll marked with deleted_at; rows remain in the DB."
            )
            admin_ops.soft_delete_diary(db, diary, datetime.now(UTC))
        db.commit()
    if hard:
        from app.workers.hard_delete import hard_delete_diary

        _run_app_hard_delete("diary", lambda: hard_delete_diary(did))
    click.echo(f"{'Hard-deleted' if hard else 'Soft-deleted'} diary {diary_id}.")


# ---------------------------------------------------------------------------
# entries
# ---------------------------------------------------------------------------

@cli.group()
def entries() -> None:
    """Manage entries."""


@entries.command("list")
@click.option("--diary-id", required=True, help="UUID of the diary.")
def entries_list(diary_id: str) -> None:
    """List all entries in a diary (including soft-deleted ones)."""
    with _make_session() as db:
        did = _parse_uuid(diary_id)
        _ops(admin_ops.find_diary, db, did)
        rows = (
            db.query(Entry)
            .filter(Entry.diary_id == did)
            .order_by(Entry.entry_date.desc())
            .all()
        )
    if not rows:
        click.echo(f"No entries found in diary {diary_id}.")
        return
    click.echo(f"{'ID':<38}  {'DATE':<12}  {'STATUS':<10}  {'SOURCE':<8}  {'TITLE'}")
    click.echo("-" * 110)
    for e in rows:
        deleted_marker = " [deleted]" if e.deleted_at else ""
        title = (e.title or "")[:40]
        click.echo(
            f"{str(e.id):<38}  {str(e.entry_date):<12}  {e.status:<10}  "
            f"{e.body_source:<8}  {title}{deleted_marker}"
        )


@entries.command("create")
@click.option("--diary-id", required=True, help="UUID of the diary.")
@click.option("--date", "entry_date", required=True, help="Entry date (YYYY-MM-DD).")
@click.option("--title", default=None, help="Entry title.")
@click.option("--body", default=None, help="Entry body markdown.")
def entries_create(diary_id: str, entry_date: str, title: str | None, body: str | None) -> None:
    """Create a manual draft entry in a diary."""
    with _make_session() as db:
        did = _parse_uuid(diary_id)
        diary = _ops(admin_ops.find_diary, db, did)
        try:
            parsed_date = date.fromisoformat(entry_date)
        except ValueError:
            raise click.ClickException(f"Invalid date {entry_date!r}. Use YYYY-MM-DD format.")
        entry = admin_ops.create_entry(db, diary, parsed_date, title, body)
        db.commit()
        db.refresh(entry)
    click.echo(f"Created entry {entry.id} (date={entry.entry_date}, status=draft).")


@entries.command("delete")
@click.option("--entry-id", required=True, help="UUID of the entry to delete.")
@click.option("--hard", is_flag=True, default=False,
              help="Permanently delete row (DB FK cascades). Default is soft delete.")
def entries_delete(entry_id: str, hard: bool) -> None:
    """Delete an entry. Soft by default (sets deleted_at)."""
    with _make_session() as db:
        eid = _parse_uuid(entry_id)
        entry = _ops(admin_ops.find_entry, db, eid)
        diary = db.query(Diary).filter(Diary.id == entry.diary_id).first()
        details = (
            f"  Diary: {diary.name if diary else 'unknown'}\n"
            f"  Date:  {entry.entry_date}\n"
            f"  Title: {entry.title or '(untitled)'}\n"
            f"  Status: {entry.status}"
        )
        if hard:
            _confirm_destructive(
                f"\n⚠  HARD DELETE: This will PERMANENTLY remove entry {entry_id}.\n"
                f"{details}\nThis cannot be undone."
            )
            admin_ops.hard_delete_entry(db, entry)
        else:
            _confirm_destructive(
                f"\nThis will soft-delete entry {entry_id}.\n{details}"
            )
            admin_ops.soft_delete_entry(db, entry, datetime.now(UTC))
        db.commit()
    click.echo(f"{'Hard-deleted' if hard else 'Soft-deleted'} entry {entry_id}.")


# ---------------------------------------------------------------------------
# photos: the photo objects, for backups and restores (tracker row 36)
# ---------------------------------------------------------------------------


def _s3_and_bucket():
    """The app's S3 client and photos bucket, from the same settings the API uses."""
    from app.core.config import get_settings
    from app.core.dependencies import get_s3

    return get_s3(), get_settings().s3_bucket_photos


def _echo_stats(stats, with_deleted: bool = False) -> None:
    # stdout carries the tar, so the counts go to stderr as one JSON line.
    counts = {"objects": stats.objects, "bytes": stats.bytes}
    if with_deleted:
        counts["deleted"] = stats.deleted
    click.echo(json.dumps(counts), err=True)


@cli.group()
def photos() -> None:
    """Photo objects in storage: export, import, digest, missing, verify."""


@photos.command("export")
def photos_export() -> None:
    """Write every object in the photos bucket to stdout as a tar."""
    from app.services.object_backup import export_bucket_tar

    s3, bucket = _s3_and_bucket()
    out = sys.stdout.buffer
    stats = export_bucket_tar(s3, bucket, out)
    out.flush()
    _echo_stats(stats)


@photos.command("import")
@click.option("--exact", is_flag=True, default=False,
              help="Afterwards delete every object the tar did not hold (an exact copy).")
def photos_import(exact: bool) -> None:
    """Put every object in the tar on stdin into the photos bucket (creates it if missing)."""
    from app.services.object_backup import import_bucket_tar

    s3, bucket = _s3_and_bucket()
    stats = import_bucket_tar(s3, bucket, sys.stdin.buffer, exact=exact)
    _echo_stats(stats, with_deleted=exact)


@photos.command("digest")
def photos_digest() -> None:
    """Print the bucket's object count, bytes and key/size digest as one JSON line."""
    from app.services.object_backup import bucket_digest

    s3, bucket = _s3_and_bucket()
    click.echo(json.dumps(bucket_digest(s3, bucket)))


@photos.command("missing")
def photos_missing() -> None:
    """Check storage holds every object the database refers to; exit 1 if any is missing.

    Prints missing=<n>, then up to 10 short hints. Keys are never printed whole:
    they hold user ids.
    """
    from app.services.backup_verify import missing_referenced_keys

    s3, bucket = _s3_and_bucket()
    with _make_session() as db:
        missing = missing_referenced_keys(db, s3, bucket)
    click.echo(f"missing={len(missing)}")
    for key in missing[:10]:
        kind = "avatar" if "/avatar/" in key else "photo"
        click.echo(f"  {kind} key {key.rsplit('/', 1)[-1][:8]}…")
    if missing:
        sys.exit(1)


@photos.command("verify")
@click.option("--limit", default=20, show_default=True, help="How many of the newest photos.")
def photos_verify(limit: int) -> None:
    """Decrypt every avatar and the newest photos with the current keys; exit 1 on any failure."""
    from app.services.backup_verify import has_photo_or_avatar_rows, verify_photo_sample

    with _make_session() as db:
        report = verify_photo_sample(db, limit=limit)
        nothing_checked = report.checked == 0 and has_photo_or_avatar_rows(db)
    click.echo(f"checked={report.checked} failures={len(report.failures)}")
    for failure in report.failures:
        click.echo(f"  {failure}")
    if report.failures or nothing_checked:
        if nothing_checked:
            click.echo("  photo rows exist but none could be checked")
        sys.exit(1)


# ---------------------------------------------------------------------------
# avatars (row 94: kept profile pictures)
# ---------------------------------------------------------------------------


@cli.group()
def avatars() -> None:
    """Kept profile pictures."""


@avatars.command("missing")
@click.option(
    "--forget",
    is_flag=True,
    help="Delete the rows whose file storage says is gone (after you have looked).",
)
def avatars_missing(forget: bool) -> None:
    """List kept pictures whose file storage says does not exist; exit 1 if any.

    The app hides such a picture at once and forgets it after 7 days. Never run
    --forget during a storage move or a restore: a store being filled looks empty
    (deploy/nuc-ops.md § B7, § B-Storage). Prints row ids only: keys hold user ids.
    """
    from app.services.backup_verify import forget_kept_avatars, gone_kept_avatars

    with _make_session() as db:
        gone = gone_kept_avatars(db)
        click.echo(f"missing={len(gone)}")
        for row_id, _user_id in gone[:10]:
            click.echo(f"  avatar row {row_id}")
        if forget:
            n = forget_kept_avatars(db, [row_id for row_id, _ in gone])
            click.echo(f"forgot={n}")
            return
    if gone:
        sys.exit(1)


# ---------------------------------------------------------------------------
# trash (deleted photos and entries, erased after 30 days)
# ---------------------------------------------------------------------------


@cli.group()
def trash() -> None:
    """Deleted photos and entries."""


@trash.command("erase")
@click.option("--dry-run", is_flag=True, help="Only count; nothing is erased or changed.")
@click.option(
    "--days-ahead",
    type=click.IntRange(min=0),
    default=0,
    help="With --dry-run: count as if it were this many days later.",
)
def trash_erase(dry_run: bool, days_ahead: int) -> None:
    """Do now what the worker does every night at 08:20 UTC (app/workers/erase.py).

    Prints counts only, never whose or what.
    """
    from dataclasses import asdict
    from datetime import timedelta

    if days_ahead and not dry_run:
        raise click.ClickException("--days-ahead only goes with --dry-run.")
    if not dry_run:
        _confirm_destructive(
            "Erases photos and entries deleted more than 30 days ago, for good. "
            "See how many first with --dry-run."
        )
    from app.services.admin_ops import run_hard_delete
    from app.workers.erase import erase_deleted

    now = datetime.now(UTC) + timedelta(days=days_ahead)
    reports = []

    async def run() -> None:
        reports.append(await erase_deleted(now=now, dry_run=dry_run))

    run_hard_delete(run)  # a loop of its own, closed properly
    for kind, counts in asdict(reports[0]).items():
        click.echo(f"{kind}: " + ", ".join(f"{name}={n}" for name, n in counts.items()))


# ---------------------------------------------------------------------------
# deletions (row 67: what a restored backup is put right with)
# ---------------------------------------------------------------------------


@cli.group()
def deletions() -> None:
    """The list of deletions. scripts/nuc/deletions-copy.sh and restore.sh run these.

    Names of people and diaries go to stderr, for the screen: never keep them in a file.
    """


def _in_the_app(work):
    """Runs work(db) in one async session of the app's own; it commits what it wants to."""
    from app.services.admin_ops import run_hard_delete

    result = []

    async def run() -> None:
        from app.core.database import get_session_factory

        async with get_session_factory()() as db:
            result.append(await work(db))

    run_hard_delete(run)  # a loop of its own, closed properly
    return result[0]


def _read_lists():
    from app.services.deletion_records import read_snapshots

    good, bad = read_snapshots(click.get_binary_stream("stdin"))
    for name, why in bad.items():
        click.echo(f"  not used: {name}: {why}", err=True)
    return good, bad


@deletions.command("export")
def deletions_export() -> None:
    """The whole list as one sealed file on stdout; its size as JSON on stderr."""
    from app.services import deletion_replay, taken_back
    from app.services.deletion_records import write_snapshot

    now = datetime.now(UTC)

    async def read(db):
        # One moment for all reads, so the header never says more than the rows.
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return (
            await deletion_replay.read_table(db),
            await deletion_replay.recording_since(db),
            await taken_back.read_table(db),
            await taken_back.recording_since(db),
        )

    records, since, small, small_since = _in_the_app(read)
    out = click.get_binary_stream("stdout")
    n = write_snapshot(
        records,
        recording_since=since or now,
        made_at=now,
        out=out,
        taken_back=small,
        taken_back_since=small_since or now,
    )
    out.flush()
    click.echo(json.dumps({"records": n}), err=True)


@deletions.command("check")
def deletions_check() -> None:
    """Reads list files on stdin; exit 1 unless at least one is whole and ours."""
    good, bad = _read_lists()
    newest = max((f.made_at for f in good), default=None)
    click.echo(
        json.dumps(
            {
                "good": len(good),
                "bad": len(bad),
                "newest": newest.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if newest else None,
                "records": max((len(f.records) + len(f.taken_back) for f in good), default=0),
            }
        )
    )
    if not good:
        sys.exit(1)


_KEEP = click.option(
    "--keep",
    multiple=True,
    help="An id from the plan to leave as that night had it, or a kind, such as `comment`.",
)
_AFTER = click.option(
    "--after-restore", is_flag=True, help="Straight after a restore, before the app starts."
)


def _to_keep(values: tuple[str, ...]) -> list:
    from app.services.taken_back import KINDS

    return [v if v in KINDS else _parse_uuid(v) for v in values]


@deletions.command("plan")
@_KEEP
@_AFTER
def deletions_plan(keep: tuple[str, ...], after_restore: bool) -> None:
    """What `apply` would do, by name, on stderr; numbers as JSON on stdout. Changes nothing."""
    from app.services import deletion_replay

    files, _ = _read_lists()
    now = datetime.now(UTC)
    wanted = _to_keep(keep)

    async def look(db):
        plan = await deletion_replay.make_plan(
            db, files, keep=wanted, after_restore=after_restore
        )
        return plan, await deletion_replay.preview(db, plan, now)

    try:
        plan, shown = _in_the_app(look)
    except deletion_replay.ReplayError as e:
        raise click.ClickException(str(e)) from None
    click.echo(f"The newest list is from {plan.newest:%Y-%m-%d %H:%M} UTC.", err=True)
    click.echo("Since that night:", err=True)
    for line in shown.lines:
        click.echo(line, err=True)
    click.echo(json.dumps(shown.counts))


@deletions.command("apply")
@_KEEP
@_AFTER
@click.option("--night", help="With --after-restore: the night restored, YYYY-MM-DD.")
@click.option(
    "--without-list", is_flag=True, help="No list: only the grace and the sign-out of a restore."
)
def deletions_apply(
    keep: tuple[str, ...], after_restore: bool, night: str | None, without_list: bool
) -> None:
    """Repeat the deletions, in one transaction. The files are on stdin, as for `plan`."""
    from app.services import deletion_replay
    from app.workers.hard_delete import hard_delete_lock

    if after_restore != bool(night):
        raise click.ClickException("--after-restore and --night go together.")
    if without_list and not after_restore:
        raise click.ClickException("--without-list only goes with --after-restore.")
    files = [] if without_list else _read_lists()[0]
    now = datetime.now(UTC)
    wanted = _to_keep(keep)

    async def work(db):
        async with hard_delete_lock(wait=True):
            if without_list:
                plan = deletion_replay.Plan(after_restore=True, with_list=False)
            else:
                plan = await deletion_replay.make_plan(
                    db, files, keep=wanted, after_restore=after_restore
                )
            await deletion_replay.apply(db, plan, night=night, now=now)
            await db.commit()
            repeated = len(plan.states) + len(plan.small.states)
            return repeated, await deletion_replay.held_diaries(db)

    try:
        repeated, held = _in_the_app(work)
    except deletion_replay.ReplayError as e:
        raise click.ClickException(str(e)) from None
    click.echo(json.dumps({"repeated": repeated, "held": len(held)}))
    if held:
        _say_held(held)


def _say_held(held: list[dict]) -> None:
    click.echo("Held, hidden from everyone, because someone they go to is not here:", err=True)
    for item in held:
        click.echo(f"  diary {item['diary']} of account {item['account']}", err=True)
    click.echo(
        "Once that person has signed up again: admin.sh deletions give <diary> <email>", err=True
    )


@deletions.command("held")
def deletions_held() -> None:
    """Diaries a restore could not give to their new owner."""
    from app.services import deletion_replay

    held = _in_the_app(deletion_replay.held_diaries)
    if held:
        _say_held(held)
    else:
        click.echo("None.")


@deletions.command("give")
@click.argument("diary")
@click.argument("email")
def deletions_give(diary: str, email: str) -> None:
    """Give a held diary to the person it belongs with, now that they have an account."""
    from app.services import deletion_replay
    from app.workers.hard_delete import hard_delete_lock

    diary_id = _parse_uuid(diary)
    _confirm_destructive("Gives the diary to that account. Its old account may then be erased.")

    async def work(db):
        async with hard_delete_lock(wait=True):
            await deletion_replay.give(db, diary_id, email, datetime.now(UTC))
            await db.commit()

    try:
        _in_the_app(work)
    except deletion_replay.ReplayError as e:
        raise click.ClickException(str(e)) from None
    click.echo("Done.")


@deletions.command("finish")
def deletions_finish() -> None:
    """Erase again, now, what the list says is gone. Exit 1 if anything is left."""
    from app.services import deletion_replay
    from app.services.admin_ops import run_hard_delete

    left: dict = {}

    async def run() -> None:
        left.update(await deletion_replay.finish())

    run_hard_delete(run)
    click.echo(json.dumps({f"{kind}_left": len(ids) for kind, ids in left.items()}))
    for kind, ids in left.items():
        for i in ids:
            click.echo(f"  still here: {kind} {i}", err=True)
    if any(left.values()):
        sys.exit(1)


@deletions.command("rehearse")
def deletions_rehearse() -> None:
    """The drill: nothing marked gone may still show, and a made-up list must work.

    Saves nothing. Refuses on production, where the pretending would lock real rows.
    """
    from app.services import deletion_replay
    from app.workers.hard_delete import hard_delete_lock

    if os.environ.get("PD_DRILL") != "1":
        raise click.ClickException("only drill.sh runs this, on its throwaway copy.")

    async def work(db):
        active = await deletion_replay.still_active(db)
        wrong = [f"marked gone but still showing: {len(i)} {k}" for k, i in active.items() if i]
        async with hard_delete_lock(wait=True):
            wrong += await deletion_replay.rehearse(db, datetime.now(UTC))
            await db.rollback()
        return wrong

    wrong = _in_the_app(work)
    for line in wrong:
        click.echo(line, err=True)
    click.echo("rehearsal failed" if wrong else "rehearsal ok")
    if wrong:
        sys.exit(1)


# ---------------------------------------------------------------------------
# llm (row 28: the local AI gateway)
# ---------------------------------------------------------------------------


@cli.group()
def llm() -> None:
    """The local AI gateway."""


@llm.command("compare")
@click.option("--limit", default=10, show_default=True, help="How many recent entries.")
@click.option("--summary", is_flag=True, default=False, help="Only PASS/FAIL and times.")
def llm_compare(limit: int, summary: bool) -> None:
    """Run the local model on recent entries and show its drafts next to the stored ones.

    Writes nothing and never calls Claude or Gemini. Works with the switch on or off.
    """
    import asyncio
    import statistics

    _load_api_env(API_ENV_FILE)
    from app.services.llm_gateway import is_set_up

    if not is_set_up():
        click.echo("The gateway is not set up (LLM_GATEWAY_URL, LLM_GATEWAY_KEY).")
        sys.exit(1)

    async def run():
        from app.services.llm_compare import compare_entries
        from app.workers import llm_gateway_check

        check = await llm_gateway_check.run_check()
        if not check or not check.get("ok"):
            return check, None
        return check, await compare_entries(limit)

    check, rows = asyncio.run(run())
    if rows is None:
        reason = (check or {}).get("reason") or "unknown"
        click.echo(f"The gateway check failed: {reason}. Nothing was sent.")
        sys.exit(1)
    for row in rows:
        verdict = "PASS" if row.passed else f"FAIL ({row.reason})"
        click.echo(f"{row.entry_date}  {verdict}  {row.seconds}s")
        if not summary:
            click.echo(f"  local:  {row.local_title or '-'}")
            click.echo(f"          {row.local_body or '-'}")
            click.echo(f"  stored (may be edited by the parent): {row.stored_title or '-'}")
            click.echo(f"          {row.stored_body or '-'}")
            click.echo("")
    passed = sum(1 for r in rows if r.passed)
    median = statistics.median([r.seconds for r in rows]) if rows else 0
    click.echo(f"passed {passed} of {len(rows)}, median {median}s")


if __name__ == "__main__":
    cli()
