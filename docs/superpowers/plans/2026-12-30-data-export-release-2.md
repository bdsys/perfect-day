# "Open this.html" (row 159, release 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Each diary's zip holds a page that shows the diary in a browser, without the app or the internet.

**Architecture:** The page is made from the same `EntryX` as `data.json`, by a Jinja template with autoescape, and is the first file in the zip. It names the photos as they are in that same zip. Nothing is resized for it: a HEIC photo is shown by the JPEG we already keep, which goes into the zip next to the original.

**Tech Stack:** Python, Jinja2 (already used by the admin panel), Next.js for two sentences on `/export`.

**Spec:** `docs/superpowers/specs/2026-12-30-data-export-design.md` (approved)

## Global Constraints

- No scripts, no request to any website, what people typed is text only.
- Other people's photos: no place, camera or time, also not in the page's words.
- Drafts and "Just for us" are marked, and are there only if ticked.
- No migration, no new data to a third party. Merge and deploy only with a new yes from Andrew.

## Decided here

- **A diary without photos gets a file too**, as soon as it has an entry. Until now it had none, so there would be no page. The page says "small" for it.
- The page has: dates, title, text, who wrote it, place, who is tagged, weather, photos, reactions, comments with their time. Calendar events, wish lists and invitations stay in the data file.
- Oldest first, like a book, with links to each month. A part says that the rest is in the other files.
- A HEIC photo without a JPEG of ours is a link to the original.
- A note at the top: unpack the zip first, or the photos don't show.
- Script, frame, form and connection are also forbidden in the page itself (`Content-Security-Policy`). Pictures aren't restricted there: phones open files under addresses of their own, and a rule could hide the photos.

## Review Focus

- A diary whose name or text holds HTML, quotes or emoji: shown as typed.
- A photo on two entries in two parts: in both zips, and shown in both pages.
- A diary with only text: one file, with a page and no photos folder.
- Two entries on one day, and an entry over several days at the edge of a part: once, in the part of its first day.
- A photo that couldn't be read: the page still opens, and "Photos left out.txt" names it.

## Tasks

- [ ] **1. Files for diaries without photos, and the JPEG beside a HEIC** (`services/export/files.py`, `services/zip_stream.py`; `tests/integration/test_export_files.py`). `PhotoFile.purpose`; `whole_file(db, user, part, drafts) -> list[SmallFile | PhotoFile]`.
- [ ] **2. The page** (`services/export/page_to_read.py`, `services/export/templates/open_this.html`; `tests/unit/test_page_to_read.py`, `tests/integration/test_export_files.py`). `write(diary, entries, shown, unit, part) -> SmallFile`.
- [ ] **3. In the download, and the words on `/export` and in "Read me.txt"** (`routers/v1/export.py`, `app/export/page.tsx`, `read_me.py`; route and page tests, `e2e/export.spec.ts` opens the page offline and counts requests).
- [ ] **4. Check**: look at the page in light and dark, phone and computer, printed; the 2,000-photo diary; notes; one whole-branch review; GitHub's checks; the full run here when Andrew says the computer is free.
