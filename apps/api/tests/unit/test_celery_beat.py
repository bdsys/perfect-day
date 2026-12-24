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
