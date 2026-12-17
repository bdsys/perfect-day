# "Already on this entry" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Google Photos pick of photos already on the entry says so instead of "No photos were picked".

**Architecture:** A new `already_there` count on `photo_imports`, set by the copy pass, returned by the API, and shown by `importMessage`.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Celery worker, pytest; Next.js, Jest.

**Spec:** `docs/superpowers/specs/2026-12-16-already-on-entry-design.md`

## Global Constraints

- Message: `${n} photo was already on this entry` / `${n} photos were already on this entry`; parts joined by ` · `.
- `already_there = max(0, on_entry - added_count)` for entry imports; library imports leave it 0.
- Migration revision `0040`, down_revision `0039`.

## Review Focus

- A redelivered pass never reports this import's own photos as already there.
- A full entry (Free plan, one photo) still counts a pick already on it.
- A pick mixing a video, a failed download and an already-there photo reports all three parts.

---

### Task 1: Worker, model, migration, API

**Files:** `apps/api/alembic/versions/0040_import_already_there.py`, `apps/api/app/models/__init__.py` (PhotoImport), `apps/api/app/workers/photo_imports.py`, `apps/api/app/routers/v1/photo_imports.py`, `apps/api/tests/integration/test_photo_imports.py`, `design/02-data-model.md`, `design/03-api-surface.md`

- [ ] Write the four integration tests named in the spec's Verification, and add `already_there: 0` to the JSON in `test_finished_pick_copies_attaches_and_counts`. Run them: FAIL.
- [ ] Add the column, model field, migration, and `PhotoImportOut.already_there`.
- [ ] In the copy loop: reset `already_there` with the per-pass counts; look up the library photo before the full check, and count it if already on the entry; count `on_entry` for new and existing links; set `already_there` before each commit.
- [ ] Run the file: PASS. Commit.

### Task 2: Web message

**Files:** `apps/web/src/lib/api.ts` (`PhotoImport.already_there`), `apps/web/src/components/PhotoImportNotice.tsx`, its test, and any test fixtures of `PhotoImport` that need the new field.

- [ ] Tests for already there alone, mixed with added, and nothing picked: FAIL.
- [ ] Add the field and the message part. PASS. `npx tsc --noEmit`. Commit with tracker row 113 set to built.
