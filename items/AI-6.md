title: Video upload with audio-music fingerprinting
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-6: Video upload with audio-music fingerprinting.** Upload a short video clip; server extracts audio; fingerprints via ACRCloud or AudD API; if a match is found, surfaces "the song playing was *X* — add as music enrichment?" Uniquely valuable because we already have an enrichment pipeline (`enrichments.source`). Depends on: item 13 (MinIO). Likely files: new `workers/fingerprint.py`, `workers/enrichments.py` (new source type), Alembic migration.
