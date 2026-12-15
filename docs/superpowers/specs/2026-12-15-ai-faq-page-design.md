# "What we do with AI" page (tracker row 95)

Status: design approved by Andrew 2026-12-15. Depends on the developer mailbox (row 111) for "how to reach us". Ships together with the sign-up agreement (row 112), which links here.

## Intent

Andrew, 2026-12-06: "I want to do a 'What we do with AI' kind of FAQ. I want to stress privacy, encryption and AI safety on this platform. We have the rights to change it as revenue and tech determines."

Core goal: a private diary families trust with a child's life. The page says, in plain words, what the AI does with that life and what it never does.

## Goals

- A public page that answers what families ask about AI, privacy and encryption, every claim true of the running app the day it ships.
- The promise to families (we tell you first, Andrew 2026-12-15, below), stated on the page, with the list of AI partners the sign-up agreement links to.
- Stays true: a change to what the AI is sent cannot ship without the page changing with it.

## Non-goals

- A full privacy policy or terms of service (a lawyer's job before public launch).

## Anti-goals

- Overclaiming: saying something is encrypted, or never sent, when it is not.

## The promise (Andrew, 2026-12-15)

Three were weighed: we ask first, for anything new; we tell you first; it may change at any time. Andrew first chose "we ask first", then changed it the same day: "So we can't get user's permission on every singel change or we'll never progress. I want to change the policy to us telling users first. Then we'll be sure to add in UI elements to give users a choice on whether or not their data is sent to third parties when it's needed." The AI itself is agreed to once, at sign-up, as a required agreement ("AI is the product"; tracker row 112). The promise is in `design/08-security-privacy.md` § Our promise to families, and in `CLAUDE.md`.

## Promise to families

This page is where the promise is stated publicly, and where changes are announced.

## Design

- **Where:** `/ai`, public, titled "What we do with AI" (address is Claude's call). Linked from the site footer and the sign-up page; listed in the sitemap (row 105); served as text to AI readers like the other public pages (row 102).
- **Form:** plain questions and answers.
- **What it covers** (each claim re-checked against the code and `design/08-security-privacy.md` on build day):
  - What the AI does: writes draft entries from the day's facts (calendar events, weather), and suggests rules when the owner asks.
  - What it is sent, and what it never is: from `build_prompt` and `_format_event_line` (`apps/api/app/workers/llm.py`) and `rule_suggestions.py`. Never photos or their locations; never Perfect Day's private links (row 107).
  - **Our AI partners**, as a list (the sign-up agreement links here): Anthropic's Claude, with Anthropic's current commercial terms on training and retention cited by link; Gemini and the local AI only as they stand on build day (today: Gemini not used in production, local AI off).
  - Safety: the AI writes only from the day's facts; a fact checker rejects drafts that add things; nothing is published until a parent approves it.
  - Encryption: photos (each with its own key) and Google connections are encrypted by the app before storage; nightly backups are encrypted. Said plainly: entry text in the database is not encrypted by the app itself; Cloudflare carries the site's traffic.
  - Who can see a diary: only people the owner invites.
  - The promise: we tell you first. We change partners and add features; changes are announced on this page before they take effect, and where something new sends families' data to a third party, the app gives a way to turn it off. The last-changed date.
  - **What's changing:** a link to the project's public code, https://github.com/bdsys/perfect-day, where every change is a pull request (Andrew, 2026-12-15: "Add a link to the perfect day github repo from the FAQ page since it's public. People can look at PRs there for now until we add a more mature change notes and roadmap section from the FAQ."). Change notes and a roadmap on the page itself come later.
  - How to reach us: the "Contact the developers" form, for signed-in families only (row 111; a signed-out visitor is sent to sign in first); replies come from pd@bdsys.net.
- **Wording:** Claude drafts from the checked facts; Andrew edits before it ships.
- **Keeping it true** (Claude's call): a test holds the list of what the AI is sent. Adding anything to the AI's input fails the test until the list and the page change together.
- **Before public launch:** a lawyer reads it (children's data has its own rules, e.g. US COPPA). Stays on the tracker.

## Verify

- Every claim on the page traced to code or a cited source, listed in the PR.
- The test fails when a field is added to the prompt without updating its list.
- Footer and sign-up links reach `/ai`; it is in `/sitemap.xml`; an AI reader gets its text.
- The partners list matches the providers the running app can call; the GitHub link opens the public repository.
- The "Contact the developers" link works for a signed-in family and leads a signed-out visitor to sign in.

## Left to the builder

Page layout within the site's style, test mechanics.
