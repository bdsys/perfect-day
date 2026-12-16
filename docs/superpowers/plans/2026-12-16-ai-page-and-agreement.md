# "What we do with AI" page and the sign-up agreement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A public page at `/ai` that says plainly what the AI does with a family's data, and a required agreement, on email sign-up and once for every other account, before any of an account's data reaches an AI partner.

**Architecture:** The page's text lives in one web module (`lib/aiPage.ts`) that the page and the AI-reader text (row 102) both render. The agreement is two columns on `users` (migration 0039). Sign-up requires it. A screen inside `AuthProvider` asks every signed-in account without one before any app page shows, like the restore-account screen. The server refuses to send a diary's data to the AI until the diary's owner has agreed, covering drafts, rule suggestions and the admin compare tool. A pinned test lists exactly what the AI is sent, so a change to the prompt fails until the page changes too.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Next.js 16, Jest, Playwright, pytest.

**Specs:** `docs/superpowers/specs/2026-12-15-ai-faq-page-design.md` (row 95) and `docs/superpowers/specs/2026-12-15-ai-signup-agreement-design.md` (row 112).

## Global Constraints

- Page address `/ai`, title "What we do with AI", public. It is linked from the site footer and the sign-up page, listed in the sitemap, and served as text to AI readers.
- Agreement version and the page's "Last changed" date are one value. It is `AI_TERMS_VERSION`, set to the ship date (`YYYY-MM-DD`), in `apps/api/app/core/ai_agreement.py` and `apps/web/src/lib/aiPage.ts`. A test fails if they differ.
- Partners on build day: Anthropic's Claude, the only provider production can call. Production has no `GEMINI_API_KEY`, and the local AI is off. Re-check both on ship day.
- Anthropic citation: https://platform.claude.com/docs/en/manage-claude/api-and-data-retention. It says retained data is "never used for model training without your express permission", and conversation content "is not retained by default" except for Covered Models, which Perfect Day does not use. Flagged content may be kept up to 2 years. Also link Anthropic's commercial retention article, https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data; re-read it on ship day.
- What the AI is sent (from `app/workers/llm.py` `build_prompt` / `_format_event_line`, and `app/services/rule_suggestions.py`):
  - the diary's settings: the child's name, the relation, the voice and the tone;
  - the entry's date or date range, and its title;
  - each calendar event's title, time, place, description (cut to length) and attendees' names;
  - the day's weather;
  - when a parent's own text is being finished or polished, that text.

  Rule suggestions send the titles and places of events on published entries. Never sent: photos, photo locations, email addresses, Perfect Day's own private links.
- Agreement text (Andrew edits before ship): see Task 4.
- Every account agrees once; there is no re-asking when the version changes (row 112 non-goal). The owner's agreement governs AI use for a diary.
- Promise to families: these rows state it publicly and record each family's agreement.

## Review Focus

1. **The agreement screen's own link to `/ai`:** a signed-in account without an agreement opens `/ai` and sees the page, not the screen again (no loop). Test in Task 4.
2. **Guest links while signed in without an agreement** (`/p/{token}`, `/s/{token}`) and the other public pages (`/`, `/plans`, `/login`, `/register`): they render normally. Test in Task 4.
3. **Agreeing twice** (double click, two tabs): 200 each time; the first `ai_agreed_at` is kept. Test in Task 1.
4. **An account pending deletion with no agreement:** the restore screen wins, and restoring still works. Test in Task 4.
5. **A diary whose viewer has agreed but owner has not:** no AI call for that diary. Test in Task 2.

---

### Task 1: Recording the agreement

**Files:**
- Create: `apps/api/app/core/ai_agreement.py` (`AI_TERMS_VERSION: str`)
- Create: `apps/api/alembic/versions/0039_ai_agreement.py` (users: `ai_agreed_at timestamptz NULL`, `ai_agreement_version text NULL`)
- Modify: `apps/api/app/models/__init__.py` (User columns), `apps/api/app/routers/v1/auth.py` (`RegisterRequest.ai_agreement: Literal[True]`; register records it; `POST /v1/auth/ai-agreement`), `apps/api/app/services/profile.py` + the `UserProfile` schema (`ai_agreed_at: datetime | None`)
- Modify every register caller to send `"ai_agreement": true`:
  - API tests (`grep -rl auth/register apps/api/tests`, 36 files);
  - e2e specs (`grep -rl auth/register apps/web/e2e`);
  - `scripts/smoke-test.sh`.
- Modify: `apps/api/tests/integration/conftest.py` `make_user`, which gains `ai_agreed: bool = True` and sets `ai_agreed_at`.
- Test: `apps/api/tests/integration/test_ai_agreement.py`

**Interfaces:**
- Produces:
  - `User.ai_agreed_at: datetime | None` and `User.ai_agreement_version: str | None`.
  - `AI_TERMS_VERSION`.
  - `POST /v1/auth/ai-agreement` → 200 `UserProfile`, using the grace dependency like `/me`.
  - `UserProfile.ai_agreed_at`.

- [ ] **Step 1: Write the failing tests**
  - `test_sign_up_records_the_agreement`: register with `ai_agreement: true` → 201; the user has `ai_agreed_at` set and `ai_agreement_version == AI_TERMS_VERSION`; `/me` shows `ai_agreed_at`.
  - `test_sign_up_without_the_agreement_is_refused`: missing, `false` → 422; no user row.
  - `test_google_sign_up_has_no_agreement_yet`: a user made through the Google path (follow `test_auth_google*` setup) → `/me` `ai_agreed_at` is null.
  - `test_agreeing_records_it_once`: unagreed user POSTs twice → 200 both; `ai_agreed_at` equals the first time.
  - `test_agreeing_needs_sign_in`: 401 signed out.
  - `test_existing_accounts_start_unagreed`: the migration adds nullable columns with no backfill (assert on a user created with `make_user(ai_agreed=False)`; plus a migration unit check that 0039 sets no server default).

- [ ] **Step 2: Run, watch them fail**

Run: `cd apps/api && /home/andrew/perfect-day/apps/api/.venv/bin/pytest tests/integration/test_ai_agreement.py -q`
Expected: FAIL (unknown field, missing route)

- [ ] **Step 3: Implement**, then update every register caller and `make_user`.

- [ ] **Step 4: Run** the new file, `tests/integration/test_auth*.py`, `ruff`, `mypy`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(api): record each account's agreement to the AI (row 112)`

### Task 2: No AI without the owner's agreement, and the pinned AI input

**Files:**
- Modify:
  - `apps/api/app/workers/llm.py` `_generate_draft`: next to the owner-active check, an owner with `ai_agreed_at is None` logs `generate_draft_skipped_no_ai_agreement` and returns, giving the draft back as the existing path does.
  - `apps/api/app/routers/v1/rules.py` `suggest_rules`: 409 `{"code": "ai_agreement_required"}` before anything is sent.
  - `apps/api/app/services/llm_compare.py`: skip entries whose diary owner has not agreed.
- Create: `apps/api/tests/unit/test_ai_input_is_pinned.py`
- Test: `apps/api/tests/integration/test_ai_agreement_enforced.py`
- Fix every test the new check breaks: unit owner stubs (`_active_owner` and similar) gain `ai_agreed_at`, and inline `User(...)` builders in drafting tests agree. List each in the ledger.

**Interfaces:**
- Consumes: Task 1's `User.ai_agreed_at`.

- [ ] **Step 1: Write the failing tests**
  - `test_no_draft_without_the_owners_agreement`: owner unagreed, a viewer agreed; run `generate_draft_for_entry` with the LLM faked → no LLM call, no `ai_calls` row, the reserved draft given back, the entry unchanged.
  - `test_draft_after_agreeing`: same diary after the owner agrees → one LLM call.
  - `test_rule_suggestions_need_the_agreement`: unagreed owner → 409 `ai_agreement_required`, the fake LLM not called.
  - `test_compare_skips_unagreed_owners`: `llm_compare`'s entry selection excludes them (follow its existing tests).
  - `test_ai_input_is_pinned` (unit): build an event whose payload sets every key with a sentinel value, including `attendees` with `email`, `htmlLink`, `creator`, `organizer`, `conferenceData`, `hangoutLink` and `attachments`, plus a diary and an entry with sentinel fields. Call `build_prompt` in all three modes. Then assert:
    - the set of sentinels found equals a pinned `SENT = {...}`;
    - every not-sent sentinel, emails among them, is absent.

    The failure message says: "What the AI is sent changed: update the /ai page (apps/web/src/lib/aiPage.ts) and this list together." Do the same for `rule_suggestions.build_prompt` with its own pinned set.

- [ ] **Step 2: Run, watch them fail** (the pinned test passes at once if the list is right. Prove it bites by adding a sentinel key to `_format_event_line` temporarily and watching it fail, then revert.)

Run: `cd apps/api && /home/andrew/perfect-day/apps/api/.venv/bin/pytest tests/integration/test_ai_agreement_enforced.py tests/unit/test_ai_input_is_pinned.py -q`

- [ ] **Step 3: Implement.** Then run `tests/unit tests/integration -k "llm or draft or rule or scan or compare"`, and fix every test the check breaks by making its owner agree, with a ledger line each.

- [ ] **Step 4: Run** the files above plus the fixed ones, `ruff`, `mypy`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(api): no AI for a diary until its owner has agreed (row 112)`

### Task 3: The "What we do with AI" page

**Files:**
- Create:
  - `apps/web/src/lib/aiPage.ts`, with `AI_TERMS_VERSION`, `AI_PAGE_TITLE`, `AI_SECTIONS: { question: string; answer: string[] }[]` (plain text with `[label](url)` links), `AI_PARTNERS` and `AGREEMENT_TEXT`;
  - `apps/web/src/app/ai/page.tsx`, a server component rendering it, with the Last changed date and links.
- Modify:
  - `apps/web/src/lib/site.ts`: `PUBLIC_PAGES` gains `{ path: '/ai', priority: 0.7 }`;
  - `apps/web/src/lib/agentMarkdown.ts`: a public `/ai` route rendering the same sections;
  - `apps/web/src/components/SiteFooter.tsx`: a "What we do with AI" link for everyone, above Contact;
  - `apps/web/src/app/register/page.tsx`: a link near the form (also added in Task 4's checkbox).
- Create: `apps/api/tests/unit/test_ai_terms_version_matches.py`, which reads `apps/web/src/lib/aiPage.ts` and asserts its `AI_TERMS_VERSION` equals the API's.
- Test: `apps/web/src/app/ai/__tests__/page.test.tsx`, `apps/web/src/lib/__tests__/agentMarkdown.test.ts` (extend), the sitemap test (extend), `SiteFooter.test.tsx` (extend)

**Interfaces:**
- Produces: `AI_TERMS_VERSION`, `AI_SECTIONS`, `AGREEMENT_TEXT` (string with one `What we do with AI` link) from `@/lib/aiPage`.

The page's questions, each answered from the Global Constraints facts. Claude drafts the answers on build day from the code, and Andrew edits before ship:
1. What does the AI do?
2. What is it sent, and what is it never sent?
3. Who are our AI partners? This lists Anthropic's Claude, with the citation and both links, and says plainly that no other partner receives families' data today.
4. Does the AI make things up? The answer covers the facts-only prompt, the fact checker that rejects drafts adding words not in the sources, and that nothing is published until a parent approves it.
5. What is encrypted?
   - The app encrypts photos before storing them, each with its own key, and does the same for Google connections. Nightly backups are encrypted.
   - Entry text in the database is not encrypted by the app itself.
   - Cloudflare carries the site's traffic.
6. Who can see a diary? Only the people its owner invites.
7. Our promise: we tell you first. We change partners and add features; changes appear here before they take effect, and anything new that sends your data to another company comes with a way to turn it off.
8. Where can I see what's changing? The answer links to https://github.com/bdsys/perfect-day, where every change is a pull request.
9. How do I reach you? "Contact the developers" (signed in; `/contact`), with replies from pd@bdsys.net.

- [ ] **Step 1: Write the failing tests**
  - The page renders the title, every question, "Last changed {AI_TERMS_VERSION formatted}", links to the Anthropic page, the GitHub repo and `/contact`.
  - `markdownFor('/ai')` returns the public text with every question (and the "covers every page" guard passes).
  - The sitemap includes `/ai`.
  - The footer has "What we do with AI" → `/ai` signed in and signed out.
  - The API version test.

- [ ] **Step 2: Run, watch them fail.** `cd apps/web && npx jest src/app/ai src/lib src/app/__tests__ src/components/__tests__/SiteFooter.test.tsx`

- [ ] **Step 3: Implement.** The page uses the site's existing article styles; no new CSS unless needed.

- [ ] **Step 4: Run** `npx jest`, `npx tsc --noEmit`, `npm run lint`, and the API version test. Expected: PASS.

- [ ] **Step 5: Commit** `feat(web): "What we do with AI" page (row 95)`

### Task 4: The agreement on sign-up and for every other account

**Files:**
- Create: `apps/web/src/components/AiAgreementScreen.tsx`
- Modify:
  - `apps/web/src/lib/api.ts`: `UserProfile.ai_agreed_at: string | null`; `auth.register` sends `ai_agreement: true`; `auth.agreeToAi(): Promise<UserProfile>`.
  - `apps/web/src/lib/auth-context.tsx`: with a user, `ai_agreed_at == null` and a gated path, render `<AiAgreementScreen />` in place of `children`. Pending deletion takes precedence. Not gated: `/`, `/ai`, `/plans`, `/login`, `/register`, `/p/*` and `/s/*`. The footer stays.
  - `apps/web/src/app/register/page.tsx`: the required checkbox. The submit button is disabled until it is ticked.
  - `apps/web/src/components/RuleSuggestions.tsx`: `ai_agreement_required` shows "Agree to the AI first: reload the page."
- Test: `apps/web/src/components/__tests__/AiAgreementScreen.test.tsx`, `apps/web/src/lib/__tests__/auth-context.test.tsx` (extend), `apps/web/src/app/register/__tests__/page.test.tsx` (extend), `RuleSuggestions` test (extend); e2e `apps/web/e2e/ai-agreement.spec.ts`

**Interfaces:**
- Consumes: Task 1's endpoint and profile field; Task 3's `AGREEMENT_TEXT`.

Agreement text (draft; Andrew edits). The checkbox label and the screen use the same text:

> Perfect Day's AI writes your draft entries and suggests rules. To do that, we send our AI partners your calendar events (titles, times, places, notes and the names of the people on them), the day's weather, your diary's name for your child, and any text you've written on an entry you ask it to finish. We never send your photos, where they were taken, or anyone's email address. We may change partners and add features, and we tell you first on What we do with AI.

- [ ] **Step 1: Write the failing tests**
  - Register: the button is disabled until the box is ticked, and `register` is called after it is ticked. The box's label links `/ai`.
  - AuthProvider:
    - an unagreed user on `/diaries` sees the screen, not the page;
    - on `/ai`, `/`, `/p/x` and `/s/x` they see the page;
    - an agreed user sees the page;
    - pending deletion with no agreement shows the restore screen.
  - AiAgreementScreen:
    - "I agree" is disabled until the box is ticked;
    - pressing it calls `agreeToAi` and then `refreshUser`;
    - an error shows "Couldn't save. Please try again.";
    - there is a "Sign out" button.
  - RuleSuggestions shows the agreement message on `ai_agreement_required`.
  - e2e: a user made unagreed through the admin CLI path, or the API with a DB update (follow existing e2e seeding), signs in, sees the screen, opens "What we do with AI" (the page, not the screen), returns, agrees, then reaches /diaries. A fresh sign-up through the form must tick the box.

- [ ] **Step 2: Run, watch them fail.** `cd apps/web && npx jest src/components src/lib src/app/register`

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `npx jest`, `npx tsc --noEmit`, `npm run lint`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(web): the AI agreement on sign-up and for every account (row 112)`

### Task 5: Docs, Andrew's wording, ship

- [ ] **Step 1: Docs.**
  - `design/02-data-model.md`: the two user columns.
  - `design/03-api-surface.md`: `ai_agreement` on register, `POST /v1/auth/ai-agreement`, and 409 `ai_agreement_required` on rule suggestions.
  - `design/08-security-privacy.md`: § What goes to the AI points to the pinned test and the page; § Our promise to families says it is live at `/ai`.
  - `design/04-llm-integration.md`: the owner-agreement gate.
  - `deploy/nuc-ops.md`: after this deploy every account sees the agreement once, and **drafting for a diary waits until its owner agrees**.
  - Tracker rows 95 and 112.

  Commit `docs: AI page and agreement (rows 95, 112)`.
- [ ] **Step 2: Andrew's wording.** Show Andrew the page text (all sections) and the agreement text; apply his edits. Set `AI_TERMS_VERSION` to the ship date in both places. Commit.
- [ ] **Step 3:** `make test-all` at the branch head. Expected: "All checks passed."
- [ ] **Step 4:** Dev-stack check; `make migrate` shows `0038 -> 0039`; smoke 17/17 (smoke registers with the agreement).
- [ ] **Step 5:** PR. The body lists every claim on the page with the code line or citation it comes from. Then CI 12/12 and the merge.
- [ ] **Step 6:** Production.
  - Database dump first, then `40-update.sh`. Expect `0038 -> 0039`, smoke 17/17 and no log errors.
  - Ship-day re-check: no `GEMINI_API_KEY`, and the local AI switch is off.
  - Live checks: `/ai` gives 200 and appears in `/sitemap.xml`; an AI reader gets its text; a signed-out register without the agreement gets 422.
- [ ] **Step 7:** Andrew's check.
  - He signs in, sees the agreement once, and agrees.
  - The next scan drafts.
  - His wife's and mom's accounts see it once at their next sign-in.
