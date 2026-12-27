"""Where the admin cards' data comes from (tracker row 62).

Every network call has a 2-second timeout and counts as down on any error, so one slow or
broken service never stops the page. Nothing here lists the whole photo store: Garage's
admin API reports the bucket's counts itself.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import redis
import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin import status_store
from app.admin.ai_costs import month_cost
from app.admin.cards import (
    Card,
    EmailRow,
    EmailStats,
    GarageInfo,
    OverdueRow,
    PeopleStats,
    PlaceListInfo,
    ScanAiStats,
    TelemetryInfo,
    backups_card,
    email_card,
    llm_gateway_card,
    people_card,
    read_status_file,
    scans_ai_card,
    site_card,
    storage_card,
    telemetry_card,
)
from app.admin.config import AdminSettings
from app.core.config import get_settings
from app.models import (
    Diary,
    EmailDailySends,
    EmailOutbox,
    LLMGeneration,
    OAuthToken,
    PlaceListStatus,
    ScanRun,
    User,
)
from app.services.email.outbox import ROUNDUP
from app.services.sharing import mask_email

log = structlog.get_logger()

TIMEOUT = 2.0
HEARTBEAT_KEY = "admin:beat_heartbeat"  # written by app.workers.beat_tasks.heartbeat
HEARTBEAT_STALE = timedelta(minutes=15)
OVERDUE_AFTER = timedelta(hours=2)
SMOKE_EMAIL_SQL = r"^smoke2?\+[0-9]+@example\.com$"


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------


def garage_info(url: str, token: str, bucket: str) -> GarageInfo | None:
    """Garage v2 admin API: cluster health, the bucket's counts, the data disk."""
    headers = {"Authorization": f"Bearer {token}"}
    try:
        with httpx.Client(base_url=url, headers=headers, timeout=TIMEOUT) as c:
            health = c.get("/v2/GetClusterHealth")
            health.raise_for_status()
            info = c.get("/v2/GetBucketInfo", params={"globalAlias": bucket})
            if info.status_code == 404:
                # A bucket made through S3 has only a local alias, under its key.
                info = c.get("/v2/GetBucketInfo", params={"id": _bucket_id(c, bucket)})
            info.raise_for_status()
            status = c.get("/v2/GetClusterStatus")
            status.raise_for_status()
        nodes = status.json()["nodes"]
        free = sum(int(n["dataPartition"]["available"]) for n in nodes if n.get("dataPartition"))
        total = sum(int(n["dataPartition"]["total"]) for n in nodes if n.get("dataPartition"))
        body = info.json()
        return GarageInfo(
            healthy=health.json().get("status") == "healthy",
            objects=int(body["objects"]),
            bytes=int(body["bytes"]),
            disk_free=free,
            disk_total=total,
        )
    except Exception as e:
        log.warning("admin_garage_unreadable", error=type(e).__name__)
        return None


def _bucket_id(c: httpx.Client, bucket: str) -> str:
    listing = c.get("/v2/ListBuckets")
    listing.raise_for_status()
    for item in listing.json():
        aliases = set(item.get("globalAliases") or [])
        aliases |= {a.get("alias") for a in item.get("localAliases") or []}
        if bucket in aliases:
            return str(item["id"])
    raise LookupError("bucket not found")


# The web server traces every request but this one (apps/web/src/lib/telemetryConfig.ts,
# WEB_PROBE_PATH; row 81), so this probe doesn't drown real traffic. A route of its own
# (apps/web/src/app/healthz/route.ts) that Next serves: it still means "the web server
# answers".
WEB_PROBE_PATH = "/healthz"


def probe_http(url: str) -> bool:
    try:
        return httpx.get(url, timeout=TIMEOUT, follow_redirects=False).is_success
    except Exception:
        return False


def ping_worker() -> bool:
    try:
        from app.workers.celery_app import celery_app

        return bool(celery_app.control.ping(timeout=TIMEOUT, limit=1))
    except Exception:
        return False


def beat_fresh(r: redis.Redis, now: datetime) -> bool:
    try:
        raw = r.get(HEARTBEAT_KEY)
        if raw is None:
            return False
        beat = datetime.fromisoformat(raw.decode() if isinstance(raw, bytes) else str(raw))
        return now - beat <= HEARTBEAT_STALE
    except Exception:
        return False


TELEMETRY_KEY = "admin:telemetry:sent"
# Alloy's exporter counters, summed over their labels. A counter is absent until the first
# send, which counts as zero.
_SENT_COUNTER = re.compile(
    r"^otelcol_exporter_sent_(?:spans|metric_points)_total(?:\{[^}]*\})?\s+([0-9.eE+-]+)(?:\s+\d+)?\s*$",
    re.MULTILINE,
)


def telemetry_info(url: str, r: redis.Redis, now: datetime) -> TelemetryInfo | None:
    """The collector's readiness and what it has sent (row 81). None when no URL is set.
    Any failure reading it is "not ready". The total and when it last changed are kept in
    Redis, so the time survives restarts of this app; if Redis can't be read the change
    time is None (unknown) and the card still renders."""
    if not url:
        return None
    base = url.rstrip("/")
    try:
        ready = httpx.get(base + "/-/ready", timeout=TIMEOUT, follow_redirects=False)
        ready.raise_for_status()
        metrics = httpx.get(base + "/metrics", timeout=TIMEOUT, follow_redirects=False)
        metrics.raise_for_status()
        total = int(sum(float(m) for m in _SENT_COUNTER.findall(metrics.text)))
    except Exception as e:
        log.warning("admin_telemetry_unreadable", error=type(e).__name__)
        return TelemetryInfo(ready=False, sent_total=0, sent_changed_at=None)
    return TelemetryInfo(True, total, _sent_changed_at(r, total, now))


def _sent_changed_at(r: redis.Redis, total: int, now: datetime) -> datetime | None:
    try:
        raw = r.get(TELEMETRY_KEY)
        if raw is not None:
            try:
                stored = json.loads(raw)
                if int(stored["total"]) == total:
                    return datetime.fromisoformat(stored["changed_at"])
            except (ValueError, TypeError, KeyError):
                pass  # garbage: start over from now
        r.set(TELEMETRY_KEY, json.dumps({"total": total, "changed_at": now.isoformat()}))
        return now
    except Exception as e:
        log.warning("admin_telemetry_state_unreadable", error=type(e).__name__)
        return None


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def scan_ai_stats(db: Session, now: datetime) -> ScanAiStats:
    day_ago = now - timedelta(hours=24)
    week_ago = now - timedelta(days=7)
    month_start = now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def count(stmt) -> int:
        return int(db.scalar(stmt) or 0)

    scans = select(func.count()).select_from(ScanRun).where(ScanRun.started_at >= day_ago)
    gens = (
        select(func.count())
        .select_from(LLMGeneration)
        .where(LLMGeneration.created_at >= month_start)
    )
    cost, unpriced = month_cost(db, now)
    return ScanAiStats(
        failed_scans_24h=count(scans.where(ScanRun.status == "failed")),
        partial_scans_24h=count(scans.where(ScanRun.status == "partial")),
        dropped_google_7d=count(
            select(func.count())
            .select_from(OAuthToken)
            .where(OAuthToken.provider == "google", OAuthToken.revoked_at >= week_ago)
        ),
        ai_drafts_month=count(gens.where(LLMGeneration.status == "success")),
        ai_failed_month=count(gens.where(LLMGeneration.status == "failed")),
        ai_cost_month=cost,
        ai_unpriced_month=unpriced,
    )


def gateway_drafts_day(db: Session, now: datetime) -> int:
    """Drafts the local gateway wrote in the last 24 hours (row 28)."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(LLMGeneration)
            .where(
                LLMGeneration.status == "success",
                LLMGeneration.model.startswith("gateway:"),
                LLMGeneration.created_at >= now - timedelta(hours=24),
            )
        )
        or 0
    )


def _counted_users():
    """Real accounts: no admins, no smoke-test accounts."""
    return (User.is_admin.is_(False), ~User.email.op("~")(SMOKE_EMAIL_SQL))


def people_stats(db: Session, now: datetime) -> PeopleStats:
    real = _counted_users()
    by_plan: dict[str, int] = {
        str(tier): int(n)
        for tier, n in db.execute(
            select(User.subscription_tier, func.count())
            .where(*real, User.deleted_at.is_(None))
            .group_by(User.subscription_tier)
        ).all()
    }

    def signups(days: int) -> int:
        since = now - timedelta(days=days)
        return int(
            db.scalar(select(func.count()).select_from(User).where(*real, User.created_at >= since))
            or 0
        )

    pending = int(
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(*real, User.deleted_at.is_not(None), User.hard_delete_after > now)
        )
        or 0
    )
    return PeopleStats(
        by_plan=by_plan,
        signups_7d=signups(7),
        signups_30d=signups(30),
        pending_deletion=pending,
    )


def overdue_deletes(db: Session, now: datetime) -> list[OverdueRow]:
    cutoff = now - OVERDUE_AFTER
    rows = [
        OverdueRow("user", uid, email, due)
        for uid, email, due in db.execute(
            select(User.id, User.email, User.hard_delete_after)
            .where(User.hard_delete_after < cutoff)
            .order_by(User.hard_delete_after)
        ).all()
    ]
    rows += [
        OverdueRow("diary", did, name, due)
        for did, name, due in db.execute(
            select(Diary.id, Diary.name, Diary.hard_delete_after)
            .where(Diary.hard_delete_after < cutoff)
            .order_by(Diary.hard_delete_after)
        ).all()
    ]
    return rows


# ---------------------------------------------------------------------------
# The cards
# ---------------------------------------------------------------------------


def email_stats(db: Session, now: datetime) -> EmailStats:
    """Sends today (the UTC day's count in email_daily_sends, as outbox.sent_today reads
    it: it outlives rows deleted with their account), failures in 24 h, mail waiting
    (pending) and the oldest, how much of it is due and the soonest next try, and the
    newest 10 rows. The admin app is synchronous, so this repeats sent_today's query."""
    sent = db.scalar(
        select(EmailDailySends.sent).where(EmailDailySends.day == now.astimezone(UTC).date())
    )
    failed = db.scalar(
        select(func.count())
        .select_from(EmailOutbox)
        .where(EmailOutbox.status == "failed", EmailOutbox.created_at >= now - timedelta(hours=24))
    )
    pending = EmailOutbox.status == "pending"
    waiting, oldest = db.execute(
        select(func.count(), func.min(EmailOutbox.created_at)).where(pending)
    ).one()
    # Due as outbox.due_ids picks them: round-ups wait while the day's cap is reached.
    due_now = [pending, EmailOutbox.next_attempt_at <= now]
    if (sent or 0) >= get_settings().email_daily_cap:
        due_now.append(EmailOutbox.kind != ROUNDUP)
    due, oldest_due = db.execute(
        select(func.count(), func.min(EmailOutbox.next_attempt_at)).where(*due_now)
    ).one()
    next_try = db.scalar(
        select(func.min(EmailOutbox.next_attempt_at)).where(
            pending, EmailOutbox.next_attempt_at > now
        )
    )
    rows = db.execute(
        select(
            EmailOutbox.kind, EmailOutbox.to_address, EmailOutbox.status, EmailOutbox.sent_at,
            EmailOutbox.created_at, EmailOutbox.last_error, EmailOutbox.attempts,
        )
        .order_by(EmailOutbox.created_at.desc())
        .limit(10)
    ).all()
    # The newest failure in 24 h: its code and when it gave up (a failed row's
    # next_attempt_at, set at its last try).
    last_failure = db.execute(
        select(EmailOutbox.last_error, EmailOutbox.next_attempt_at)
        .where(EmailOutbox.status == "failed", EmailOutbox.created_at >= now - timedelta(hours=24))
        .order_by(EmailOutbox.next_attempt_at.desc())
        .limit(1)
    ).first()
    return EmailStats(
        sent_today=int(sent or 0),
        failed_24h=int(failed or 0),
        waiting=int(waiting or 0),
        oldest_waiting=oldest,
        due=int(due or 0),
        oldest_due=oldest_due,
        next_try=next_try,
        recent=[
            EmailRow(kind, mask_email(to), status, sent_at or created, reason, attempts)
            for kind, to, status, sent_at, created, reason, attempts in rows
        ],
        last_failure=(
            (last_failure[0], last_failure[1])
            if last_failure is not None and last_failure[0]
            else None
        ),
    )


def place_list_info(db: Session) -> PlaceListInfo:
    """The offline town list's status row (row 89)."""
    row = db.get(PlaceListStatus, 1)
    max_age = get_settings().place_list_max_age_days
    if row is None:
        return PlaceListInfo(None, None, None, None, max_age)
    return PlaceListInfo(row.row_count, row.loaded_at, row.last_error, row.last_error_at, max_age)


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        log.warning("admin_source_unreadable", source=fn.__name__, error=type(e).__name__)
        return None


def build_cards(db: Session, r: redis.Redis, settings: AdminSettings, now: datetime) -> list[Card]:
    """Backups, Storage, Site, Scans and AI, Local AI, People, Email, and Performance data
    where it is set up. One bad source spoils only its card.

    The database reads stay in this thread (a Session is not thread-safe); only the
    network probes run side by side, so the page waits for the slowest, not their sum.
    """
    with ThreadPoolExecutor(max_workers=5) as pool:
        garage_f = pool.submit(
            garage_info,
            settings.garage_admin_url,
            settings.garage_admin_token,
            get_settings().s3_bucket_photos,
        )
        api_f = pool.submit(probe_http, settings.admin_api_url.rstrip("/") + "/readyz")
        web_f = pool.submit(probe_http, settings.admin_web_url.rstrip("/") + WEB_PROBE_PATH)
        worker_f = pool.submit(ping_worker)
        telemetry_f = pool.submit(_safe, telemetry_info, settings.admin_telemetry_url, r, now)

        status_dir = settings.admin_status_dir
        backup = read_status_file(status_dir, "backup-status.json")
        drill = read_status_file(status_dir, "drill-status.json")
        deploy = read_status_file(status_dir, "deploy-status.json")
        deletions = read_status_file(status_dir, "deletions-status.json")
        held = _safe(status_store.get_status, db, status_store.DELETIONS_HELD) or {}
        offsite = _safe(status_store.get_status, db, status_store.OFFSITE)
        model_check = _safe(status_store.get_status, db, status_store.MODEL_CHECK)
        gateway_switch = _safe(status_store.get_status, db, status_store.LLM_GATEWAY)
        gateway_check = _safe(status_store.get_status, db, status_store.LLM_GATEWAY_CHECK)
        gateway_day = _safe(gateway_drafts_day, db, now)
        scans = _safe(scan_ai_stats, db, now)
        people = _safe(people_stats, db, now)
        overdue = _safe(overdue_deletes, db, now)
        places = _safe(place_list_info, db)
        email = _safe(email_stats, db, now)
        beat = beat_fresh(r, now)

        probes = {
            "api": api_f.result(),
            "web": web_f.result(),
            "worker": worker_f.result(),
            "beat": beat,
        }
        garage = garage_f.result()
        telemetry = telemetry_f.result()

    result = [
        backups_card(backup, drill, offsite, now, deletions, len(held.get("items", []))),
        storage_card(garage, now),
        site_card(deploy, probes, settings.origin_cert_not_after, now, places=places),
        scans_ai_card(scans, model_check, now),
        # Set up means a URL: the admin container is never given the gateway's key.
        llm_gateway_card(
            bool(get_settings().llm_gateway_url), gateway_switch, gateway_check, gateway_day, now
        ),
        people_card(people, overdue, now),
        email_card(email, now, get_settings().email_daily_cap),
    ]
    if settings.admin_telemetry_url:  # row 81: only where the collector is set up
        result.append(telemetry_card(telemetry, now))
    return result
