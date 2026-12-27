# Accepting again when the terms change (row 133)

"Andrew" marks what he decided (2026-12-23 and 2026-12-24). "Call" marks what the builder filled in. How it works now, and how to ask again: `design/08-security-privacy.md` § Our promise to families.

## Why

One box at sign-up covers the terms, the privacy policy and the AI. Nothing asked again when they changed, and everyone who joined before 2026-12-23 accepted only the AI part.

## Goals

1. A change that matters to families asks everyone again, once each, on every device, and not only at sign-in (Andrew). Marked by hand in the release (Andrew).
2. Someone who missed several sees a sentence for each and agrees once.
3. Diaries carry on meanwhile, unless the change is about what the AI is sent; then nothing goes to the AI until the owner accepts (Andrew).
4. The API refuses what the screen covers.
5. Nobody loses what they were typing.

## Non-goals

- Asking about typos or a page's new date (Andrew).
- An email or notice that the terms changed; comparing old and new text; a page listing one's own acceptances.

## Anti-goals

- Locking families out: by a bad version, by a new route nobody thought about, or by hiding the way to leave.
- Shutting a family out of a diary because its owner hasn't pressed a button. Each person answers for themselves.

## Constraints

- The check must cost no query: it reads the account's row, which every request has loaded.
- The release before this one must run on the new schema, for a rollback.

## Approaches (calls)

- **Which changes ask.** A numbered list in code, not dates: `AI_TERMS_VERSION` moves often, sometimes twice before anyone accepts, and two changes on one day would be one date. Accounts from before the list have no number; theirs is worked out from the version they agreed to, so the migration fills nothing in.
- **Refused by default.** `get_current_user` checks; the few open routes use another dependency. The other way round, a forgotten route would be a hole.
- **The Profile page stays open whole**, as it was, except connecting Google, which starts reading new data. There is no "download my data" feature; if one is built, it belongs on the open list: leaving with your data must not need an agreement.
- **An open tab.** The refused request waits, the agreement covers the page, and the request goes again after agreeing, so a save is saved. The page behind stays mounted, and keeps the same `user` object: the entry, settings and rule pages load again when it changes, over what was typed. The screen's links open in a new tab then.
- **What was shown is what is accepted.** The screen sends the number it showed, so a change that comes out while it is open asks again.

## The four tests of the vision

Costs effort: one screen, rarely. Serves private and deliberate: a new company or a new rule isn't slipped past anyone. Facts-only and "the family sees it" are untouched.

**Promise to families:** touched. Nothing new is collected but the record of agreeing, which `/privacy` now names. `/ai` stays true as it is.

## Verify

`test_agreement.py` (who is asked), `test_agreement_routes.py` (every route), `test_accept_again.py` (the API, what is stored, the AI), `acceptAgain.test.tsx` (an open tab), `e2e/accept-again.spec.ts`.
