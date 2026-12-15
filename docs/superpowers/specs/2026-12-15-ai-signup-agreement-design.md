# Sign-up agreement to the AI (tracker row 112)

Status: design approved by Andrew 2026-12-15. Small change. Ships together with the "What we do with AI" page (row 95), which it links to.

## Intent

Andrew, 2026-12-15: "for existing stuff like LLM doing diary and rule processing we'll add a checkbox to user signup saying 'hey we're doing this and sending this data to our llm partners. You can find our partners here (unauthenticated FAQ page).' We also disclose that we make changes to partners and add features." And: "make it a required agreement, AI is the product."

Under the promise "we tell you first" (`design/08-security-privacy.md` § Our promise to families), families agree once to what drafts and rule suggestions send to our AI partners; later changes are announced on the page.

## Promise to families

This is the sign-up half of the promise: the one agreement every account gives before any of its data reaches an AI partner.

## Goals

- No account's data reaches an AI partner before that account has agreed.
- Every way into an account meets the agreement: email sign-up, Google sign-up, and accounts made before it existed.

## Non-goals

- An "AI off" mode: the agreement is required (Andrew: "AI is the product").
- Asking again when partners change: changes are announced on the page.

## Approaches

Weighed: a required agreement, or a real choice with an AI-off mode (manual entries only). Andrew chose the required agreement.

## Design

- **The checkbox** (wording drafted with row 95, Andrew edits): "Perfect Day's AI writes your draft entries and suggests rules. To do that, we send your calendar events (titles, times, places, notes and who's on them), the day's weather and your diary's name for your child to our AI partners. We never send your photos. We may change partners and add features, and we tell you on this page first: What we do with AI." Linked to `/ai`. Required: the sign-up button stays off until it is ticked.
- **Record:** on the user, when they agreed and which version of the wording (a short version string, e.g. the page's last-changed date). The server refuses an email sign-up without it.
- **Google sign-up and existing accounts:** a one-time page with the same text and checkbox, shown right after sign-in to any account without a recorded agreement, before anything else in the app. Existing accounts (Andrew's, family, test accounts) see it once at their next sign-in.
- **Enforced on the server:** until the diary owner has agreed, no draft is sent to an AI partner for that diary (scans still collect events; drafting waits), and "Generate rules with AI" is refused. This is what keeps the promise if someone skips the page.
- **Whose agreement counts:** every account agrees, since everyone signs up through the same form, including people invited to view or edit a diary. The drafting check uses the diary owner's agreement, since the owner's diary and calendar drive the draft; "Generate rules with AI" uses the owner's too, as only owners can use it.

## Verify

- Email sign-up without the box ticked: the button stays off; the API refuses the request.
- A new Google account lands on the agreement page and cannot reach diaries until it agrees.
- An existing account sees the page once, then never again.
- A diary whose owner has not agreed makes no AI call (the AI-cost record from row 109 stays empty for it) and rule suggestions return an error; after agreeing, the next scan drafts.

## Left to the builder

Field names, the agreement page's path, the migration number.
