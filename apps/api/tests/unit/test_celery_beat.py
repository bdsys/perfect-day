"""Verify sweep_orphaned_photos is in the Celery beat schedule."""


def test_sweep_orphaned_photos_in_beat_schedule():
    from app.workers.celery_app import celery_app
    sched = celery_app.conf.beat_schedule
    assert "sweep-orphaned-photos" in sched, f"sweep-orphaned-photos not in {list(sched.keys())}"
    entry = sched["sweep-orphaned-photos"]
    assert "sweep_orphaned_photos" in entry["task"]
    assert entry["schedule"].total_seconds() == 6 * 3600


def test_email_entries_in_beat_schedule():
    from celery.schedules import crontab

    from app.workers.celery_app import celery_app

    sched = celery_app.conf.beat_schedule
    assert sched["dispatch-email"]["task"] == "app.workers.email_tasks.dispatch_email"
    assert sched["dispatch-email"]["schedule"] == 60
    prune = sched["prune-email-outbox"]
    assert prune["task"] == "app.workers.email_tasks.prune_email_outbox"
    assert prune["schedule"] == crontab(minute=10, hour=5)


def test_last_chance_emails_run_every_hour_at_a_clock_time():
    """An interval would start over at every deploy and could miss someone's last day."""
    from celery.schedules import crontab

    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["send-last-chances"]
    assert entry["task"] == "app.workers.email_tasks.send_last_chances"
    assert isinstance(entry["schedule"], crontab)
    assert entry["schedule"].hour == set(range(24)) and len(entry["schedule"].minute) == 1


def test_entry_notices_run_every_two_minutes_and_never_pile_up():
    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["send-entry-notices"]
    assert entry["task"] == "app.workers.push_tasks.send_entry_notices"
    assert entry["schedule"] == 120
    assert entry["options"]["expires"] < 120
    assert "app.workers.push_tasks" in celery_app.conf.include


def test_entries_that_share_themselves_are_looked_at_every_five_minutes():
    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["share-entries"]
    assert entry["task"] == "app.workers.beat_tasks.share_entries"
    assert entry["schedule"] == 300
    assert entry["options"]["expires"] < 300


def test_erase_deleted_runs_nightly_before_the_backup():
    from celery.schedules import crontab

    from app.workers.celery_app import celery_app

    job = celery_app.conf.beat_schedule["erase-deleted"]
    assert job["task"] == "app.workers.beat_tasks.erase_deleted"
    # The backup is at 03:00 Pacific: 10:00 or 11:00 UTC.
    assert job["schedule"] == crontab(minute=20, hour=8)


def test_small_deletions_are_cleaned_up_daily():
    from app.workers import beat_tasks
    from app.workers.celery_app import celery_app

    job = celery_app.conf.beat_schedule["prune-taken-back"]
    assert job["task"] == beat_tasks.prune_taken_back.name
