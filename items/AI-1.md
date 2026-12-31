title: Vision photo captioning + smart photo selection
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-1: Vision photo captioning + smart photo selection.** When generating an entry draft, send photo metadata (timestamp, GPS, user captions) to a vision-capable Claude model to generate short captions, then have the LLM rank and select the 3–5 best photos to embed in the entry. Transforms a collection of snapshots into a curated visual narrative. Promotes the existing L3 backlog item in `design/09-poc-scope.md`. Depends on: item 13 (MinIO), item 14 (Google Photos). Likely files: `workers/llm.py`, `workers/tasks.py`, new `workers/vision.py`. Tier: Family (unlimited), Plus (50 captions/month).
