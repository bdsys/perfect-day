# Privacy policy page: design and plan (row 35, step 7)

**Why:** Google won't publish the production project without a public privacy policy link ("Provide users a link to your public privacy policy", Andrew's console, 2026-12-23). Until it is published, Calendar and Photos disconnect every 7 days. Google also expects the policy to cover the data accessed, used, shared and protected, and its retention and deletion (<https://support.google.com/cloud/answer/13806988>).

**Decided (Andrew, 2026-12-23):** a page at `/privacy`, with the text he approved that day; build, merge and deploy it.

**Approaches:** (1) a real `/privacy` page, chosen; (2) give Google the `/ai` page: quicker, but it says nothing about retention or deletion; (3) a document hosted elsewhere: Google wants it on the app's own domain.

**Promise to families:** nothing changes in how data is handled, and no new third party. The page writes down what is already true.

## Design

- `apps/web/src/lib/privacyPage.ts` holds the title, the date and the text. The page and its AI-reader copy (`lib/agentMarkdown.ts`) both render from it, as `/ai` does from `lib/aiPage.ts`.
- `/privacy` is public, in the sitemap, and open to a signed-in account that hasn't agreed to the AI yet.
- Linked from the footer on every page, and from sign-in and sign-up (a new tab on sign-up, so what was typed is kept).
- Every sentence must be true of the running code. Today a trashed entry and a deleted photo's file are **not** erased after 30 days; the page says so. PR #252 changes that and must change this text with it.

Added to the approved text after checking the code: guests' photos, messages to the developers and invited people's email addresses are collected; place names go to Open-Meteo; a diary handed over, and photos in someone else's diary, stay when an account is deleted (`workers/handover.py`).

## Terms of service (added at Andrew's request, 2026-12-23)

`/terms`, "just in case" Google asks for that link too: same form, same places (footer, sign-in, sign-up, sitemap, markdown copy), text in `apps/web/src/lib/termsPage.ts`. `/privacy` and `/terms` link to each other. A test fails when paid plans start, because the terms need payment rules first.

## One agreement at sign-up (Andrew, 2026-12-23)

"Enforce an acceptance on account creation like we do the AI policy. Perhaps combine them into a concise single check box."

- One box: an adult, the terms, the privacy policy, and what the AI is sent (that part stays, because it is the consent to send it). It replaces row 112's text on the sign-up form and on the one-time "Before you start" screen, which every Google sign-up sees.
- The server already refuses an email sign-up without `ai_agreement: true` and stores the version agreed to. `AI_TERMS_VERSION` moves to 2026-12-23; that version or later means all three were accepted. No migration, and the field keeps its name.
- People who already have an account are not asked now. Asking again when the pages change, them included, is tracker row 133.

## Steps

- [ ] Failing tests: the page, its markdown copy, sitemap, footer, sign-in, sign-up, opening it before the AI agreement
- [ ] The text, the page and the links
- [ ] `make test-all`, then the dev-stack check (`make up`, `migrate`, `down`, `up`, `test-smoke`, `down`)
- [ ] PR, CI green, merge, deploy with `40-update.sh`
- [ ] Live: `/privacy` answers 200 signed out and shows the text, is in `sitemap.xml`, and the footer links to it
- [ ] Andrew: enter `https://perfectday.andrewlass.com/privacy` under Branding, then **Publish app**

## Not included

A public home page. Google didn't ask for one to publish; Stage 2 (verification) needs it. A lawyer reads `/privacy` and `/terms` with `/ai` before a public launch.
