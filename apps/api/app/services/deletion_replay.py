"""Putting a restored database right with the list of deletions (row 67).

A restored night brings back what people deleted, handed over or took back since. This puts
every account, diary, entry and photo in its last recorded state, and ends again the access
that was ended, before anyone can use the app. It erases nothing itself: what was erased is
marked due, and `finish` runs the app's own hard delete, which also moves photos that live on
in other people's diaries. The small things (comments, wishes, passwords: row 141) are in
services/taken_back.py; `plan`, `apply` and `finish` here do them in the same go.

Run by scripts/nuc/restore.sh through `manage.py deletions`, with the api, worker and beat
stopped. The design: docs/superpowers/specs/2026-12-22-row-67-deletions-survive-restore-design.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, delete, func, insert, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import status_store
from app.core.auth import deletion_state
from app.models import (
    AdminStatus,
    DeletionRecord,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryPhoto,
    Invitation,
    OAuthToken,
    Photo,
    PublicLink,
    ReceivedPhoto,
    RefreshToken,
    User,
)
from app.services import erasing, self_share, taken_back
from app.services.deletion_records import (
    RECORD_FIELDS,
    REPLAYING,
    SINCE_KEY,
    Record,
    Snapshot,
    Subject,
    TakenBack,
    last_states,
    missing_records,
)
from app.services.entry_access import JUST_US, PUBLISHED

# Nothing still waiting or in the trash goes for good sooner than this after a restore: an
# outage must not use up someone's week, and what they took back in the lost hour can be
# taken back again.
GRACE = timedelta(days=2)
_status = status_store.get_status_async
ROWS: dict[str, Any] = {"account": User, "diary": Diary, "entry": Entry, "photo": Photo}
ENDS_ACCESS: dict[str, Any] = {
    "member": DiaryPermission,
    "invitation": Invitation,
    "link": PublicLink,
}


class ReplayError(RuntimeError):
    """The list can't be applied. Its text is for whoever runs the restore: no names."""


@dataclass
class Plan:
    """What `apply` will do. `states` holds what to repeat; `kept` and `changed_since`
    stay as they are here."""

    after_restore: bool
    with_list: bool = True
    missing: list[Record] = field(default_factory=list)
    states: dict[Subject, Record] = field(default_factory=dict)
    kept: set[Subject] = field(default_factory=set)
    changed_since: set[Subject] = field(default_factory=set)
    # Records from before an earlier restore that was done without the list.
    set_aside: int = 0
    # The table began at this very restore: the night is from before there was a list.
    night_is_older: bool = False
    newest: datetime | None = None
    recording_since: datetime | None = None
    small: taken_back.SmallPlan = field(default_factory=taken_back.SmallPlan)

    def gone(self, subject: str) -> set[uuid.UUID]:
        return {i for (kind, i), r in self.states.items() if kind == subject and r.gone}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


async def recording_since(db: AsyncSession) -> datetime | None:
    row = await db.get(AdminStatus, SINCE_KEY)
    return datetime.fromisoformat(row.value["since"]) if row is not None else None


async def read_table(db: AsyncSession) -> list[Record]:
    columns = [getattr(DeletionRecord, name) for name in RECORD_FIELDS]
    rows = await db.execute(select(*columns).order_by(DeletionRecord.seq))
    return [Record(**row._mapping) for row in rows]


async def make_plan(
    db: AsyncSession,
    files: list[Snapshot],
    *,
    keep: Collection[uuid.UUID | str] = (),
    after_restore: bool,
) -> Plan:
    """Compare the files with the table. Reads only. *keep* holds ids, and kinds of small
    things (taken_back.KINDS)."""
    if not files:
        raise ReplayError("no usable list of deletions")
    newest = max(files, key=lambda f: f.made_at)
    plan = Plan(
        after_restore=after_restore,
        newest=newest.made_at,
        recording_since=min(f.recording_since for f in files),
    )
    table = await read_table(db)
    began = await recording_since(db)
    # Migration 0069 has only just run here, so what the table holds is its own starting
    # point, counted from 1 again. The files know better.
    plan.night_is_older = after_restore and began is not None and began > newest.made_at
    if plan.night_is_older:
        table = []

    missing = missing_records((r for f in files for r in f.records), {r.id for r in table})
    last = (await _status(db, status_store.LAST_RESTORE)) or {}
    if after_restore and last.get("ignore_before"):
        # An earlier restore was done without the list, on purpose. What had been deleted
        # before it has been in use again since; an old record doesn't delete it now.
        at = datetime.fromisoformat(last["ignore_before"])
        now_missing = [r for r in missing if r.at >= at]
        plan.set_aside = len(missing) - len(now_missing)
        missing = now_missing
    plan.missing = missing
    plan.states = last_states(missing)
    if not after_restore and "seq" in last:
        plan.changed_since = {r.key for r in table if r.seq > last["seq"]} & set(plan.states)
    plan.kept = await _kept(db, {k for k in keep if isinstance(k, uuid.UUID)}, plan.states)
    for subject in plan.kept | plan.changed_since:
        del plan.states[subject]
    plan.small = await taken_back.make_plan(
        db,
        files,
        keep=[k for k in keep if isinstance(k, str)],
        after_restore=after_restore,
        last_restore=last,
    )
    return plan


async def _kept(
    db: AsyncSession, keep: set[uuid.UUID], states: dict[Subject, Record]
) -> set[Subject]:
    """The subjects to leave as the night has them: those named, and what is in them."""
    if not keep:
        return set()
    unknown = keep - {i for _, i in states}
    if unknown:
        raise ReplayError("not in the plan: " + ", ".join(sorted(map(str, unknown))))
    diaries = keep | set(
        await db.scalars(select(Diary.id).where(Diary.owner_user_id.in_(list(keep))))
    )
    entries = keep | set(
        await db.scalars(select(Entry.id).where(Entry.diary_id.in_(list(diaries))))
    )
    inside = {"account": keep, "diary": diaries, "entry": entries}
    return {(kind, i) for kind, i in states if i in inside.get(kind, keep)}


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


async def apply(db: AsyncSession, plan: Plan, *, night: str | None, now: datetime) -> None:
    """Carry the plan out in the caller's transaction; the caller commits, holding
    `hard_delete_lock`. Doing it twice changes nothing the second time."""
    await db.execute(REPLAYING)
    if plan.with_list:
        accounts = {u.id: u for u in await db.scalars(select(User))}
        await _end_access(db, plan, now)
        held = await _diaries(db, plan, accounts, now)
        await _entries(db, plan, now)
        await _photos(db, plan, now)
        await _accounts(db, plan, accounts, held, now)
        await db.flush()
        await taken_back.apply(db, plan.small, after_restore=plan.after_restore, now=now)
    else:
        held = []
    if plan.after_restore:
        await _grace(db, plan, now)
        await _sign_everyone_out(db, now)
        await self_share.stop_all(db, now)
    await _add_records(db, plan)
    await _write_status(db, plan, held, night, now)
    await db.flush()


async def _end_access(db: AsyncSession, plan: Plan, now: datetime) -> None:
    """People taken off a diary, links turned off, invitations withdrawn."""
    ids = {kind: plan.gone(kind) for kind in ENDS_ACCESS}
    for model in (DiaryPermission, Invitation):
        kind = "member" if model is DiaryPermission else "invitation"
        await db.execute(delete(model).where(model.id.in_(list(ids[kind]))))
    await db.execute(
        update(PublicLink)
        .where(PublicLink.id.in_(list(ids["link"])), PublicLink.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def _diaries(
    db: AsyncSession, plan: Plan, accounts: dict[uuid.UUID, User], now: datetime
) -> list[dict]:
    """Returns the diaries that can't be put right: someone they belong with isn't here."""
    from app.workers.handover import give_diary

    records = {i: r for (kind, i), r in plan.states.items() if kind == "diary"}
    diaries = await db.scalars(
        select(Diary).where(Diary.id.in_(list(records))).order_by(Diary.id).with_for_update()
    )
    held: list[dict] = []
    for diary in diaries.all():
        record = records[diary.id]
        if record.gone:
            diary.deleted_at = diary.deleted_at or record.deleted_at or record.at
            diary.hard_delete_after = min(record.at, now)
            diary.scan_enabled = False
            continue
        owner, chosen = record.owner_user_id, record.handover_to_user_id
        wanted = next((i for i in (owner, chosen) if i is not None and i not in accounts), None)
        if wanted is not None:
            held.append(
                {
                    "diary": str(diary.id),
                    "account": str(diary.owner_user_id),
                    "for": str(wanted),
                    "owns": wanted == owner,
                }
            )
            diary.deleted_at = diary.deleted_at or now
            diary.hard_delete_after = None  # the hourly job leaves it alone
            diary.scan_enabled = False
            continue
        if owner is not None and owner != diary.owner_user_id:
            await give_diary(db, diary, owner)
        elif record.deleted_at is None and diary.deleted_at is not None:
            diary.scan_enabled = True  # as taking it out of the trash does
        if record.deleted_at is not None:
            diary.scan_enabled = False
        diary.deleted_at = record.deleted_at
        diary.hard_delete_after = record.hard_delete_after
        diary.handover_to_user_id = chosen
        if chosen is not None:
            await _let_in(db, diary, chosen)
        await db.flush()
    return held


async def _let_in(db: AsyncSession, diary: Diary, user_id: uuid.UUID) -> None:
    """The hand-over goes to members only, and this one may have joined after the night."""
    there = await db.scalar(
        select(DiaryPermission.id).where(
            DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user_id
        )
    )
    if there is None:
        db.add(DiaryPermission(diary_id=diary.id, user_id=user_id, role="viewer"))


def _item_date(record: Record, now: datetime) -> datetime | None:
    """When the entry or photo counts as deleted. One erased for good is long overdue."""
    if not record.gone:
        return record.deleted_at
    return min(record.deleted_at or now, now - erasing.ERASE_AFTER - timedelta(days=1))


async def _entries(db: AsyncSession, plan: Plan, now: datetime) -> None:
    for (kind, entry_id), record in plan.states.items():
        if kind == "entry":
            await db.execute(
                update(Entry)
                .where(Entry.id == entry_id)
                .values(deleted_at=_item_date(record, now))
                .execution_options(synchronize_session=False)
            )


async def _photos(db: AsyncSession, plan: Plan, now: datetime) -> None:
    deleted: set[uuid.UUID] = set()
    for (kind, photo_id), record in plan.states.items():
        if kind != "photo":
            continue
        date = _item_date(record, now)
        await db.execute(
            update(Photo)
            .where(Photo.id == photo_id)
            .values(deleted_at=date)
            .execution_options(synchronize_session=False)
        )
        if date is not None:
            deleted.add(photo_id)
    # The night may still have it in a "Photos sent to you" box, which would keep it.
    await db.execute(delete(ReceivedPhoto).where(ReceivedPhoto.photo_id.in_(list(deleted))))
    await db.execute(
        update(Diary)
        .where(Diary.cover_photo_id.in_(list(plan.gone("photo"))))
        .values(cover_photo_id=None)
    )


async def _accounts(
    db: AsyncSession,
    plan: Plan,
    accounts: dict[uuid.UUID, User],
    held: list[dict],
    now: datetime,
) -> None:
    for user in accounts.values():
        record = plan.states.get(("account", user.id))
        if record is not None:  # or the owner could undo what they can't undo today
            user.deleted_by_admin = bool(record.by_admin)
        waiting_diaries = [item for item in held if item["account"] == str(user.id)]
        if waiting_diaries:
            # A diary of theirs waits for someone who isn't here, so the account can't be
            # erased yet, and nobody may use it.
            deadline = record.hard_delete_after if record else user.hard_delete_after
            for item in waiting_diaries:
                item["erase"] = record is not None and record.gone
                item["deadline"] = deadline.isoformat() if deadline else None
            before = record.deleted_at if record else None
            user.deleted_at = user.deleted_at or before or now
            user.hard_delete_after = None
        elif record is None:
            continue
        elif record.gone:
            user.deleted_at = user.deleted_at or record.deleted_at or record.at
            user.hard_delete_after = min(record.at, now)
        else:
            user.deleted_at = record.deleted_at
            user.hard_delete_after = record.hard_delete_after
            if record.deleted_at is not None:
                # Asking for deletion ended the Google connection.
                await db.execute(delete(OAuthToken).where(OAuthToken.user_id == user.id))


async def _grace(db: AsyncSession, plan: Plan, now: datetime) -> None:
    for model, kind in ((User, "account"), (Diary, "diary")):
        await db.execute(
            update(model)
            .where(
                model.hard_delete_after < now + GRACE,
                model.id.not_in(list(plan.gone(kind))),
            )
            .values(hard_delete_after=now + GRACE)
            .execution_options(synchronize_session=False)
        )
    oldest = now - erasing.ERASE_AFTER + GRACE
    for item, kind in ((Entry, "entry"), (Photo, "photo")):
        await db.execute(
            update(item)
            .where(item.deleted_at < oldest, item.id.not_in(list(plan.gone(kind))))
            .values(deleted_at=oldest)
            .execution_options(synchronize_session=False)
        )


async def _sign_everyone_out(db: AsyncSession, now: datetime) -> None:
    """The night holds sign-ins that people have ended since. This also stops the phone
    notices of those sessions (services/entry_notices.py, session_lives)."""
    await db.execute(
        update(RefreshToken).where(RefreshToken.revoked_at.is_(None)).values(revoked_at=now)
    )


async def _add_records(db: AsyncSession, plan: Plan) -> None:
    if plan.night_is_older:
        await db.execute(delete(DeletionRecord))
    if plan.missing:
        rows = [{name: getattr(r, name) for name in RECORD_FIELDS} for r in plan.missing]
        for start in range(0, len(rows), 1000):
            await db.execute(insert(DeletionRecord), rows[start : start + 1000])
    await db.execute(
        text(
            "SELECT setval(pg_get_serial_sequence('deletion_records', 'seq'), "
            "GREATEST((SELECT max(seq) FROM deletion_records), "
            "(SELECT last_value FROM deletion_records_seq_seq)))"
        )
    )
    # What ends up different from the list gets a record of how it is now, so that the next
    # restore repeats this decision and not the old record.
    # Held diaries and accounts get none: the next restore must hold them again.
    different = plan.kept | plan.changed_since
    if not plan.after_restore:
        # Applied late: what has been recorded since the restore must not outrank these.
        for record in plan.states.values():
            again = {name: getattr(record, name) for name in RECORD_FIELDS[3:]}
            await db.execute(insert(DeletionRecord).values(again))
    for kind, subject_id in sorted(different, key=lambda s: (s[0], str(s[1]))):
        await _record_now(db, kind, subject_id)


async def _record_now(db: AsyncSession, kind: str, subject_id: uuid.UUID) -> None:
    empty = literal(None)
    if kind not in ROWS:
        model = ENDS_ACCESS[kind]
        ended = model.revoked_at.is_not(None) if model is PublicLink else literal(False)
        query = select(literal(kind), model.id, ended).where(model.id == subject_id)
        columns = ["subject", "subject_id", "gone"]
    else:
        model = ROWS[kind]
        query = select(
            literal(kind),
            model.id,
            literal(False),
            model.deleted_at,
            model.hard_delete_after if kind in ("account", "diary") else empty,
            model.owner_user_id if kind == "diary" else empty,
            model.handover_to_user_id if kind == "diary" else empty,
            model.deleted_by_admin if kind == "account" else empty,
        ).where(model.id == subject_id)
        columns = [
            "subject",
            "subject_id",
            "gone",
            "deleted_at",
            "hard_delete_after",
            "owner_user_id",
            "handover_to_user_id",
            "by_admin",
        ]
    row = (await db.execute(query)).first()
    if row is not None:
        await db.execute(insert(DeletionRecord).values(dict(zip(columns, row, strict=True))))


async def _write_status(
    db: AsyncSession, plan: Plan, held: list[dict], night: str | None, now: datetime
) -> None:
    if plan.night_is_older and plan.recording_since is not None:
        await status_store.set_status_async(
            db, SINCE_KEY, {"since": plan.recording_since.isoformat()}, now
        )
    if plan.after_restore:
        seq = await db.scalar(select(func.coalesce(func.max(DeletionRecord.seq), 0)))
        before = (await _status(db, status_store.LAST_RESTORE)) or {}
        value = {
            "night": night,
            "at": now.isoformat(),
            "seq": seq,
            "taken_back_seq": await taken_back.last_seq(db),
            "ignore_before": before.get("ignore_before") if plan.with_list else now.isoformat(),
        }
        await status_store.set_status_async(db, status_store.LAST_RESTORE, value, now)
    elif plan.with_list:
        last = await _status(db, status_store.LAST_RESTORE)
        if last is not None:
            await status_store.set_status_async(
                db, status_store.LAST_RESTORE, {**last, "ignore_before": None}, now
            )
    if held:
        items = await held_diaries(db)
        have = {item["diary"] for item in items}
        items += [item for item in held if item["diary"] not in have]
        await status_store.set_status_async(db, status_store.DELETIONS_HELD, {"items": items}, now)


# ---------------------------------------------------------------------------
# Diaries whose new owner isn't here
# ---------------------------------------------------------------------------


async def held_diaries(db: AsyncSession) -> list[dict]:
    return list(((await _status(db, status_store.DELETIONS_HELD)) or {}).get("items", []))


async def give(db: AsyncSession, diary_id: uuid.UUID, email: str, now: datetime) -> None:
    """Finish a held hand-over once its recipient has signed up again. The caller commits,
    holding `hard_delete_lock`. Recorded by the triggers like any other change."""
    from app.workers.handover import give_diary

    items = await held_diaries(db)
    item = next((i for i in items if i["diary"] == str(diary_id)), None)
    if item is None:
        raise ReplayError("that diary is not being held")
    user = await db.scalar(
        select(User).where(User.email == email.strip().lower()).with_for_update(read=True)
    )
    if user is None or deletion_state(user, now) != "active":
        raise ReplayError("nobody with that address has an active account")
    diary = await db.scalar(select(Diary).where(Diary.id == diary_id).with_for_update())
    if diary is not None:
        diary.deleted_at = None
        diary.hard_delete_after = None
        if item["owns"]:
            await give_diary(db, diary, user.id)
        else:
            diary.handover_to_user_id = user.id
            await _let_in(db, diary, user.id)
        await db.flush()
    items.remove(item)
    account = await db.get(User, uuid.UUID(item["account"]))
    if account is not None and not any(i["account"] == item["account"] for i in items):
        # Its last one: the account goes on to where it was.
        if item["erase"]:
            account.hard_delete_after = now
        elif item["deadline"]:
            deadline = datetime.fromisoformat(item["deadline"])
            account.hard_delete_after = max(deadline, now + GRACE)
    await status_store.set_status_async(db, status_store.DELETIONS_HELD, {"items": items}, now)
    await db.flush()


# ---------------------------------------------------------------------------
# Finish: erase again, and look
# ---------------------------------------------------------------------------


async def back_again(db: AsyncSession) -> dict[str, list[uuid.UUID]]:
    """What the list says is gone for good and is here all the same, by kind. Not an account
    held for its diary: it goes once the diary has been given."""
    held = {uuid.UUID(item["account"]) for item in await held_diaries(db)}
    newest = (
        select(DeletionRecord.subject, DeletionRecord.subject_id, DeletionRecord.gone)
        .distinct(DeletionRecord.subject, DeletionRecord.subject_id)
        .order_by(DeletionRecord.subject, DeletionRecord.subject_id, DeletionRecord.seq.desc())
        .subquery()
    )
    return {
        kind: list(
            await db.scalars(
                select(model.id)
                .join(newest, newest.c.subject_id == model.id)
                .where(newest.c.subject == kind, newest.c.gone, model.id.not_in(list(held)))
                .order_by(model.id)
            )
        )
        for kind, model in ROWS.items()
    }


async def still_active(db: AsyncSession) -> dict[str, Collection[uuid.UUID]]:
    """Of `back_again`, what someone could still see: the drill's check."""
    back = await back_again(db)
    big = {
        kind: list(
            await db.scalars(
                select(model.id).where(model.id.in_(back[kind]), model.deleted_at.is_(None))
            )
        )
        for kind, model in ROWS.items()
    }
    return {**big, **await taken_back.still_showing(db)}


async def finish() -> dict[str, Collection[uuid.UUID]]:
    """Erase again now, with the app's own jobs, what the list says is gone. Returns what is
    still left. Safe to repeat."""
    from app.workers.beat_tasks import _run_hard_deletes
    from app.workers.erase import erase_named
    from app.workers.hard_delete import hard_delete_lock
    from app.workers.utils import db_session

    async with db_session() as db:
        moved, entries = await _diaries_missing_photos(db), await _entries_out_of_place(db)
        moved = sorted({*moved, *await _diaries_without_home(db)})
    async with hard_delete_lock(wait=True):
        await _run_hard_deletes()
    async with db_session() as db:
        back = await back_again(db)
    await erase_named(back["entry"], back["photo"])
    async with db_session() as db:
        await taken_back.erase(db)
    _refresh_places(moved, entries)
    async with db_session() as db:
        return {**await back_again(db), **await taken_back.back_again(db)}


async def _diaries_missing_photos(db: AsyncSession) -> list[uuid.UUID]:
    """Live diaries with an entry that had a photo which is deleted: the entry's place may
    have come from it."""
    return list(
        await db.scalars(
            select(Entry.diary_id)
            .join(EntryPhoto, EntryPhoto.entry_id == Entry.id)
            .join(Photo, Photo.id == EntryPhoto.photo_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(
                Photo.deleted_at.is_not(None),
                Entry.deleted_at.is_(None),
                Diary.deleted_at.is_(None),
            )
            .distinct()
        )
    )


async def _entries_out_of_place(db: AsyncSession) -> list[uuid.UUID]:
    """Entries whose place came from a photo that is no longer on them."""
    has_one = (
        select(Photo.id)
        .join(EntryPhoto, EntryPhoto.photo_id == Photo.id)
        .where(EntryPhoto.entry_id == Entry.id, Photo.deleted_at.is_(None), Photo.lat.is_not(None))
        .exists()
    )
    return list(
        await db.scalars(
            select(Entry.id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(
                Entry.location_source == "photo",
                Entry.deleted_at.is_(None),
                Diary.deleted_at.is_(None),
                ~has_one,
            )
        )
    )


async def _diaries_without_home(db: AsyncSession) -> list[uuid.UUID]:
    """Live diaries whose home place was removed, with an entry still placed there."""
    return list(
        await db.scalars(
            select(Diary.id)
            .join(Entry, Entry.diary_id == Diary.id)
            .where(
                Diary.lat.is_(None),
                Diary.deleted_at.is_(None),
                Entry.deleted_at.is_(None),
                Entry.location_source == "home",
            )
            .distinct()
        )
    )


def _refresh_places(diary_ids: list[uuid.UUID], entry_ids: list[uuid.UUID]) -> None:
    import structlog

    from app.workers.tasks import queue_location_refresh, refresh_diary_locations

    for entry_id in entry_ids:
        queue_location_refresh(entry_id)
    for diary_id in diary_ids:
        try:
            refresh_diary_locations.delay(str(diary_id))
        except Exception as e:
            structlog.get_logger().warning("deletions_places_not_queued", error=type(e).__name__)
            return


# ---------------------------------------------------------------------------
# What the person at the keyboard sees
# ---------------------------------------------------------------------------


@dataclass
class Preview:
    """`counts` may be logged; `lines` hold names and go to the screen only."""

    counts: dict[str, int]
    lines: list[str]


async def preview(db: AsyncSession, plan: Plan, now: datetime) -> Preview:
    """What `apply` would change here, from the restored database as it is."""
    counts: dict[str, int] = {}
    lines: list[str] = []

    def add(what: str, line: str | None = None, *, n: int = 1) -> None:
        counts[what] = counts.get(what, 0) + n
        if line is not None:
            lines.append(f"  {what:<22} {line}")

    accounts = {u.id: u for u in await db.scalars(select(User))}
    diaries = {d.id: d for d in await db.scalars(select(Diary))}

    def person(user_id: uuid.UUID | None) -> str:
        user = accounts.get(user_id) if user_id else None
        if user is None:
            return "someone who signed up after that night"
        return f"{user.display_name or 'no name'}, {user.email}"

    # Someone a diary belongs with isn't here: the diary and its account are held.
    on_hold = {
        i
        for (kind, i), r in plan.states.items()
        if kind == "diary"
        and i in diaries
        and not r.gone
        and {r.owner_user_id, r.handover_to_user_id} - {None} - set(accounts)
    }
    accounts_on_hold = {diaries[i].owner_user_id for i in on_hold}

    async def size(user_id: uuid.UUID) -> str:
        photos = await db.scalar(
            select(func.count())
            .select_from(Photo)
            .where(Photo.user_id == user_id, Photo.deleted_at.is_(None))
        )
        own = sum(d.owner_user_id == user_id and d.deleted_at is None for d in diaries.values())
        return f"{own} diaries, {photos} photos"

    for (kind, i), record in plan.states.items():
        if kind == "account" and (user := accounts.get(i)):
            who = f"{person(i)} ({await size(i)})  [{i}]"
            if i in accounts_on_hold:
                add("HOLD account", who)
            elif record.gone:
                add("delete account", who)
            elif record.deleted_at is not None:
                add("account waiting", f"{who}, asked {record.deleted_at:%Y-%m-%d}")
            elif deletion_state(user, now) != "active":
                add("keep account", f"{who}, its owner took the deletion back")
        elif kind == "diary" and (diary := diaries.get(i)):
            name = f'"{diary.name}" of {person(diary.owner_user_id)}  [{i}]'
            if record.gone:
                add("delete diary", name)
            elif i in on_hold:
                add("HOLD diary", f"{name}: it goes to someone who signed up after that night")
            else:
                if record.owner_user_id not in (None, diary.owner_user_id):
                    add("hand over diary", f"{name} to {person(record.owner_user_id)}")
                if record.deleted_at is not None:
                    add("diary in the trash", name)
                elif diary.deleted_at is not None:
                    add("keep diary", f"{name}, taken out of the trash")

    for model, kind in ((Entry, "entry"), (Photo, "photo")):
        states = {i: r for (k, i), r in plan.states.items() if k == kind}
        here = await db.execute(
            select(model.id, model.deleted_at).where(model.id.in_(list(states)))
        )
        many = "entries" if kind == "entry" else "photos"
        for item_id, deleted_at in here:
            record = states[item_id]
            if record.gone:
                add(f"erase {many}")
            elif record.deleted_at is not None:
                add(f"{many} deleted")
            elif deleted_at is not None:
                add(f"{many} kept")

    for kind, what in (
        ("member", "people taken off"),
        ("invitation", "invitations ended"),
        ("link", "links turned off"),
    ):
        table = ENDS_ACCESS[kind]
        query = select(func.count()).select_from(table).where(table.id.in_(list(plan.gone(kind))))
        if table is PublicLink:
            query = query.where(PublicLink.revoked_at.is_(None))
        if n := await db.scalar(query):
            add(what, n=n)

    for what, n in counts.items():
        if not any(line.startswith(f"  {what} ") for line in lines):
            lines.append(f"  {what:<22} {n}")
    if plan.kept:
        lines.append(f"  left as that night had it, as you asked: {len(plan.kept)}")
    if plan.changed_since:
        lines.append(f"  left alone, changed since the restore: {len(plan.changed_since)}")
    if plan.set_aside:
        lines.append(
            f"  left alone, from before an earlier restore without the list: {plan.set_aside}"
        )
    if plan.night_is_older and plan.recording_since is not None:
        lines.append(
            "  That night is from before the list was kept. What was deleted between it and "
            f"{plan.recording_since:%Y-%m-%d} can't be known."
        )
    small_counts, small_lines = await taken_back.preview(db, plan.small)
    counts |= small_counts
    lines += small_lines
    return Preview(counts=counts, lines=lines or ["  nothing: that night is up to date"])


# ---------------------------------------------------------------------------
# The drill's rehearsal
# ---------------------------------------------------------------------------


async def rehearse(db: AsyncSession, now: datetime) -> list[str]:
    """Most nights have nothing to repeat, so pretend: the oldest account with a diary is
    gone, its diary went to someone else, the newest photo was erased, the newest comment was
    deleted, the oldest password changed, the newest entry everyone sees was made "Just for
    us" and an editor made view-only. Returns what went wrong. The caller rolls back.
    Only ever on the drill's throwaway copy."""
    table = await read_table(db)
    top = max((r.seq for r in table), default=0)
    blank = Record(id=uuid.uuid4(), seq=0, at=now, subject="", subject_id=uuid.uuid4(), gone=True)
    made: list[Record] = []

    def pretend(subject: str, subject_id: uuid.UUID, **state) -> None:
        made.append(
            replace(
                blank,
                id=uuid.uuid4(),
                seq=top + len(made) + 1,
                subject=subject,
                subject_id=subject_id,
                **state,
            )
        )

    active = User.deleted_at.is_(None)
    diary = await db.scalar(
        select(Diary)
        .join(User, User.id == Diary.owner_user_id)
        .where(active, Diary.deleted_at.is_(None))
        .order_by(User.created_at, Diary.created_at, Diary.id)
        .limit(1)
    )
    if diary is None:
        return []
    # Read now: nothing loaded here may be touched after expire_all() below.
    diary_id, old_owner = diary.id, diary.owner_user_id
    heir = await db.scalar(
        select(User.id).where(active, User.id != old_owner).order_by(User.created_at).limit(1)
    )
    photo_id = await db.scalar(
        select(Photo.id)
        .where(Photo.deleted_at.is_(None))
        .order_by(Photo.created_at.desc())
        .limit(1)
    )
    if heir is not None:
        pretend("diary", diary_id, gone=False, owner_user_id=heir)
    if photo_id is not None:
        pretend("photo", photo_id)
    pretend("account", old_owner)
    comment_id = await db.scalar(
        select(EntryComment.id).order_by(EntryComment.created_at.desc()).limit(1)
    )
    has_password = select(User.id, User.password_hash).where(
        active, User.password_hash.is_not(None)
    )
    password = (await db.execute(has_password.order_by(User.created_at).limit(1))).first()
    small = await taken_back.read_table(db)
    top = await taken_back.last_seq(db)
    entry_id = await db.scalar(
        select(Entry.id)
        .where(Entry.status == PUBLISHED, Entry.deleted_at.is_(None))
        .order_by(Entry.created_at.desc())
        .limit(1)
    )
    # Not the one who gets the diary above: they stop being a member of it.
    editor_id = await db.scalar(
        select(DiaryPermission.id)
        .where(
            DiaryPermission.role == taken_back.EDITOR,
            DiaryPermission.user_id.is_distinct_from(heir),
        )
        .order_by(DiaryPermission.created_at.desc())
        .limit(1)
    )
    for kind, i, state in (
        ("comment", comment_id, taken_back.GONE),
        ("password", password.id if password else None, taken_back.GONE),
        ("entry_hidden", entry_id, JUST_US),
        ("member_viewer", editor_id, taken_back.VIEWER),
    ):
        if i is not None:
            top += 1
            small.append(TakenBack(uuid.uuid4(), top, now, kind, i, state))

    began = await recording_since(db) or now
    files = [Snapshot(now, began, table + made, began, small)]
    plan = await make_plan(db, files, after_restore=False)
    await apply(db, plan, night=None, now=now)

    db.expire_all()
    wrong: list[str] = []
    account = await db.get(User, old_owner)
    if account is None or deletion_state(account, now) != "blocked":
        wrong.append("the account marked gone can still be used")
    if heir is not None:
        moved = await db.scalar(select(Diary.owner_user_id).where(Diary.id == diary_id))
        if moved != heir:
            wrong.append("the diary did not go to its new owner")
    if photo_id is not None and await db.scalar(
        select(case((Photo.deleted_at.is_(None), 1), else_=0)).where(Photo.id == photo_id)
    ):
        wrong.append("the photo marked gone still shows")
    if comment_id is not None and await db.get(EntryComment, comment_id) is not None:
        wrong.append("the comment marked gone is still there")
    if password is not None and password.password_hash == await db.scalar(
        select(User.password_hash).where(User.id == password.id)
    ):
        wrong.append("the password that was changed still works")
    if entry_id is not None and JUST_US != await db.scalar(
        select(Entry.status).where(Entry.id == entry_id)
    ):
        wrong.append("the entry that was hidden still shows")
    if editor_id is not None and taken_back.VIEWER != await db.scalar(
        select(DiaryPermission.role).where(DiaryPermission.id == editor_id)
    ):
        wrong.append("the editor made view-only is still an editor")
    return wrong
