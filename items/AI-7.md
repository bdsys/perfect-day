title: AI title + tag suggestions on manual entries
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-7: AI title + tag suggestions on manual entries.** While a user types a manual entry body, suggest a title and 1–3 tags via a debounced `POST /v1/entries/{id}/suggest` call. Cheap; closes Day One Gold parity gap. No new schema required. Likely files: new `routers/suggest.py`, `services/suggest.py`.
