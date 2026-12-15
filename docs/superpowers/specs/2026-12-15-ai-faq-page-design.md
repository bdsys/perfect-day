# "What we do with AI" page (tracker row 95)

Status: design approved by Andrew 2026-12-15. Depends on the developer mailbox (row 111) for "how to reach us".

## Intent

Andrew, 2026-12-06: "I want to do a 'What we do with AI' kind of FAQ. I want to stress privacy, encryption and AI safety on this platform. We have the rights to change it as revenue and tech determines."

Core goal: a private diary families trust with a child's life. The page says, in plain words, what the AI does with that life and what it never does.

## Goals

- A public page that answers what families ask about AI, privacy and encryption, every claim true of the running app the day it ships.
- The promise to families (Andrew, 2026-12-15, below), stated on the page.
- Stays true: a change to what the AI is sent cannot ship without the page changing with it.

## Non-goals

- A full privacy policy or terms of service (a lawyer's job before public launch).

## Anti-goals

- Overclaiming: saying something is encrypted, or never sent, when it is not.

## The promise (Andrew chose 1, 2026-12-15: "go with we ask first for anything new")

1. **Chosen: we ask first, for anything new.** Any change that sends a child's photos or data somewhere new (a new AI company, a print partner) needs the family's yes first. Other changes are announced before they take effect. The page shows the date it last changed.
2. We tell you first: notice, and continued use counts as agreeing. More room, weaker privacy story.
3. It may change at any time, with a date. Undercuts the page.

Andrew: "This needs to be added to docs as a guiding light for any changes so we are true to our users." It is in `design/08-security-privacy.md` § Our promise to families, and in `CLAUDE.md`.

## Promise to families

This page is where the promise is stated publicly.

## Design

- **Where:** `/ai`, public, titled "What we do with AI" (address is Claude's call). Linked from the site footer and the sign-up page; listed in the sitemap (row 105); served as text to AI readers like the other public pages (row 102).
- **Form:** plain questions and answers.
- **What it covers** (each claim re-checked against the code and `design/08-security-privacy.md` on build day):
  - What the AI does: writes draft entries from the day's facts (calendar events, weather), and suggests rules when the owner asks.
  - What it is sent, and what it never is: from `build_prompt` and `_format_event_line` (`apps/api/app/workers/llm.py`) and `rule_suggestions.py`. Never photos or their locations; never Perfect Day's private links (row 107).
  - Who runs it: Anthropic's Claude, with Anthropic's current commercial terms on training and retention cited by link. Gemini and the local AI only as they stand on build day (today: Gemini not used in production, local AI off).
  - Safety: the AI writes only from the day's facts; a fact checker rejects drafts that add things; nothing is published until a parent approves it.
  - Encryption: photos (each with its own key) and Google connections are encrypted by the app before storage; nightly backups are encrypted. Said plainly: entry text in the database is not encrypted by the app itself; Cloudflare carries the site's traffic.
  - Who can see a diary: only people the owner invites.
  - The promise, above, and the last-changed date.
  - How to reach us: the "Contact the developers" form for signed-in families (row 111); replies come from pd@bdsys.net.
- **Wording:** Claude drafts from the checked facts; Andrew edits before it ships.
- **Keeping it true** (Claude's call): a test holds the list of what the AI is sent. Adding anything to the AI's input fails the test until the list and the page change together.
- **Before public launch:** a lawyer reads it (children's data has its own rules, e.g. US COPPA). Stays on the tracker.

## Verify

- Every claim on the page traced to code or a cited source, listed in the PR.
- The test fails when a field is added to the prompt without updating its list.
- Footer and sign-up links reach `/ai`; it is in `/sitemap.xml`; an AI reader gets its text.
- The "Contact the developers" link works for a signed-in family and leads a signed-out visitor to sign in.

## Left to the builder

Page layout within the site's style, test mechanics.
