title: Auto recaps & anniversaries
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-3: Auto recaps & anniversaries.** Auto-generate weekly/monthly/year-in-review summary entries from the user's own published entries. Scheduled Celery beat task. "On This Day" surfacing UI shows entries from same date in prior years (also covers P-1). Trigger: weekly on Sunday night, monthly on 1st, annual on Dec 31. Likely files: `workers/tasks.py` (new beat tasks), `workers/recap.py`, `routers/entries.py` (filter by date-of-year).
