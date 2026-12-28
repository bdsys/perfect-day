"""The version of what families agree to about the AI (tracker rows 95 and 112).

It is also the "Last changed" date of the public "What we do with AI" page, so the
web copy in `apps/web/src/lib/aiPage.ts` must hold the same value; a unit test checks
that. Change both on the day the page or the agreement changes.

Since 2026-12-23 the agreement is one box for the terms of service, the privacy policy and
the AI: an account whose `ai_agreement_version` is that date or later accepted all three.
An older version, or none, means the terms were never accepted. Moving this date asks nobody
again: the changes that do are listed in app/core/agreement.py (row 133).
"""

AI_TERMS_VERSION = "2026-12-28"
