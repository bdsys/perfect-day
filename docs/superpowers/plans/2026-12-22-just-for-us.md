# "Just for us" Entries Implementation Plan

**Goal:** A parent can publish an entry that only the diary's owner and editors see. Everyone else can't tell it exists.

**Architecture:** A third entry status, `just_us`, so code that asks for `published` hides such an entry instead of showing it. One module, `services/entry_access.py`, says who may know about an entry, and every read that answers a person goes through it. Two tests fail when a new read forgets.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, pytest; Next.js, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-22-just-for-us-design.md`

## Global Constraints

- The default audience is everyone; the choice is never remembered.
- A viewer, a downgraded editor and a stranger get the answer they would get if the entry had never been written: 404 before any 403.
- Publish never changes an entry that is already published.
- Migration 0067 revises 0052 on the branch; the lead re-chains it at merge. Its downgrade makes private entries drafts, never published.
- Nothing new goes to the AI or any other company.
- 360 px wide, light and dark, existing colours.

## Review Focus

1. **Two parents, one stale page:** one publishes just for us, the other still sees Publish or Unpublish. Neither may open the entry to everyone.
2. **A 403 where a missing entry gives 404:** every endpoint with an entry in its path.
3. **The page cursor:** a hidden entry's id must be refused like an unknown one.
4. **An editor on paper only:** the owner's plan changed. Both the per-diary and the many-diaries form of the rule must agree.
5. **Merging with the open branches:** each new read needs a line in the guard test, or the rule.

## Tasks

- [x] **1. The rule** (`services/entry_access.py`), with unit tests.
- [x] **2. The status:** model and migration 0067, with an up-down-up test on real rows.
- [x] **3. Every read:** entries, Feed, bell, talk, people, photos, sent photos, round-up; the AI writer and admin counts.
- [x] **4. Endpoints:** `audience` on publish, `PUT …/audience`, no unpublish while private.
- [x] **5. The guards:** the code test and the no-trace test.
- [x] **6. Web:** the box, the line and its button, labels, comment caption, looking again on return, Sharing and hand-over wording, `/ai`.
- [x] **7. Browser test** on a 360 px screen.
- [ ] **8. CI green**, then the browser tests once on GitHub.
- [ ] **9. At merge:** the lines for the branches that merged first (they are in the PR), re-chain the migration, move `AI_TERMS_VERSION` if the day changed.
- [ ] **10. After deploy:** the check in the spec, then the design docs it lists.
