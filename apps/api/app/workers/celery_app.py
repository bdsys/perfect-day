from __future__ import annotations

from datetime import timedelta

from celery import Celery
from celery.schedules import crontab
from celery.signals import (
    after_setup_logger,
    after_setup_task_logger,
    beat_init,
    worker_process_init,
)

from app.core.config import get_settings
from app.core.logging import configure_logging, quiet_http_loggers
from app.core.telemetry import setup_telemetry


def create_celery() -> Celery:
    settings = get_settings()

    app = Celery(
        "perfect_day",
        broker=settings.celery_broker_url,
        backend=settings.celery_result_backend,
        # Failures and retries carry safe text in production (row 78).
        task_cls="app.workers.scrubbed_task:ScrubbedTask",
        include=[
            "app.workers.tasks",
            "app.workers.beat_tasks",
            "app.workers.model_check",
            "app.workers.llm_gateway_check",
            "app.workers.guest_photos",
            "app.workers.shared_photos",
            "app.workers.place_list",
            "app.workers.log_retention",
            "app.workers.log_rules",
            "app.workers.email_tasks",
            "app.workers.push_tasks",
        ],
    )

    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        # Nothing reads task results, and a failed task's result would keep its error
        # text in Redis for a day (row 78).
        task_ignore_result=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        beat_schedule={
            "dispatch-due-scans": {
                "task": "app.workers.beat_tasks.dispatch_due_scans",
                "schedule": 300,  # every 5 minutes
            },
            "process-hard-deletes": {
                "task": "app.workers.beat_tasks.process_hard_deletes",
                "schedule": 3600,  # every hour
            },
            # Photos and trashed entries deleted 30 days ago go for good.
            "erase-deleted": {
                "task": "app.workers.beat_tasks.erase_deleted",
                # A clock time, not an interval: frequent deploys restart beat. Before the
                # nightly backup (10:00 or 11:00 UTC), so that night's copy is without them.
                "schedule": crontab(minute=20, hour=8),
            },
            "check-anthropic-model": {
                "task": "app.workers.model_check.check_anthropic_model",
                # A clock time, not an interval: an interval restarts from zero
                # whenever beat restarts, so frequent deploys would starve it.
                "schedule": crontab(minute=0, hour=6, day_of_week="mon"),
            },
            "sweep-stuck-photo-imports": {
                "task": "app.workers.beat_tasks.sweep_stuck_photo_imports",
                "schedule": timedelta(minutes=10),
            },
            # The local AI gateway's group is still laptop-only (row 28). Does nothing
            # until the gateway is set up.
            "check-llm-gateway": {
                "task": "app.workers.llm_gateway_check.check_llm_gateway",
                "schedule": timedelta(minutes=10),
            },
            "release-lost-ai-drafts": {
                "task": "app.workers.beat_tasks.release_lost_ai_drafts",
                "schedule": timedelta(minutes=10),
            },
            # Row 112: drafts skipped before someone agreed to the AI, if the queue was
            # down when they agreed. Most runs find nobody and stop.
            "retry-ai-catch-up": {
                "task": "app.workers.beat_tasks.retry_ai_catch_up",
                "schedule": timedelta(minutes=10),
            },
            "clear-old-food-notes": {
                "task": "app.workers.beat_tasks.clear_old_food_notes",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=30, hour=12),
            },
            # Row 123: a message's IP goes when the server logs it is matched against do.
            "clear-old-message-ips": {
                "task": "app.workers.beat_tasks.clear_old_message_ips",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=40, hour=4),
            },
            # Row 135: sign-in sessions go a week after they expire.
            "delete-expired-sessions": {
                "task": "app.workers.beat_tasks.delete_expired_sessions",
                "schedule": crontab(minute=50, hour=4),
            },
            # The record of each scan goes after 90 days.
            "delete-old-scan-runs": {
                "task": "app.workers.beat_tasks.delete_old_scan_runs",
                "schedule": crontab(minute=55, hour=4),
            },
            # Row 141: small deletions no backup is old enough to need any more.
            "prune-taken-back": {
                "task": "app.workers.beat_tasks.prune_taken_back",
                "schedule": crontab(minute=0, hour=5),
            },
            "sweep-guest-photos": {
                "task": "app.workers.beat_tasks.sweep_guest_photos",
                "schedule": timedelta(minutes=10),
            },
            "admin-heartbeat": {
                # The admin panel's Beat check (row 62); stale after 15 minutes.
                "task": "app.workers.beat_tasks.heartbeat",
                "schedule": timedelta(minutes=5),
            },
            # Row 89: load the town list, and refresh it once it is older than
            # PLACE_LIST_MAX_AGE_DAYS. Most runs read one row and stop.
            "refresh-place-list": {
                "task": "app.workers.place_list.refresh_place_list",
                "schedule": timedelta(hours=1),
            },
            # Row 115: delete log lines older than LOG_RETENTION_DAYS (NUC only).
            "prune-logs": {
                "task": "app.workers.log_retention.prune_logs",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=30, hour=4),
            },
            # Row 117: delete stored lines a "Don't keep" log rule matches (NUC only).
            "delete-dropped-log-lines": {
                "task": "app.workers.log_rules.delete_dropped",
                "schedule": 900,  # every 15 minutes
            },
            # Row 127: send due outbox mail (the safety net behind send_email.delay).
            "dispatch-email": {
                "task": "app.workers.email_tasks.dispatch_email",
                "schedule": 60,
            },
            # Row 127: queue the weekly round-up for people whose local time is
            # Saturday 09:00-11:59 (R22). Every hour, so every time zone gets its turn.
            "send-roundups": {
                "task": "app.workers.email_tasks.send_roundups",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=5),
            },
            # Row 49: one more email to a deleted account, the day before it is gone. A run
            # that is missed or repeated makes it late, never lost or doubled.
            "send-last-chances": {
                "task": "app.workers.email_tasks.send_last_chances",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=20),
            },
            "prune-email-outbox": {
                "task": "app.workers.email_tasks.prune_email_outbox",
                # A clock time, not an interval: frequent deploys restart beat.
                "schedule": crontab(minute=10, hour=5),
            },
            # Phone notices about new entries. Late runs are dropped, not queued up: the
            # next one works everything out again.
            "send-entry-notices": {
                "task": "app.workers.push_tasks.send_entry_notices",
                "schedule": 120,
                "options": {"expires": 110},
            },
            # Row 169: drafts that share themselves, 24 hours after a photo was added.
            "share-entries": {
                "task": "app.workers.beat_tasks.share_entries",
                "schedule": 300,
                "options": {"expires": 290},
            },
            "sweep-orphaned-photos": {
                "task": "app.workers.beat_tasks.sweep_orphaned_photos",
                "schedule": timedelta(hours=6),
            },
        },
    )

    return app


celery_app = create_celery()


# `--loglevel=info` sets the root logger to INFO: keep httpx from logging Google base
# URLs after Celery has set up its loggers. The worker logs as the API does: in
# production, error text that can hold saved data is scrubbed, and the handlers Celery
# just made get the filter (row 78).
@after_setup_logger.connect
def on_after_setup_logger(logger=None, **kwargs) -> None:
    configure_logging(get_settings().env)
    quiet_http_loggers()


@after_setup_task_logger.connect
def on_after_setup_task_logger(logger=None, **kwargs) -> None:
    configure_logging(get_settings().env)
    quiet_http_loggers()


# Row 81: telemetry (off unless OTEL_EXPORTER_OTLP_ENDPOINT is set) starts in each worker
# child after the fork: the export thread and connections must belong to the process
# that uses them.
@worker_process_init.connect
def on_worker_process_init(**kwargs) -> None:
    setup_telemetry("worker")


@beat_init.connect
def on_beat_init(**kwargs) -> None:
    setup_telemetry("beat")


quiet_http_loggers()
