# Round Weather Coordinates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open-Meteo receives coordinates rounded to 2 decimals, and the public page says so.

**Architecture:** One change in `fetch_daily`, the only sender of coordinates; the page text and docs follow.

**Tech Stack:** Python (FastAPI worker, pytest), Next.js (Jest).

**Spec:** `docs/superpowers/specs/2026-12-16-round-weather-coordinates-design.md`

## Global Constraints

- 2 decimals, formatted `f"{x:.2f}"`, negative zero sent as `0.00`.
- Page wording: "the entry’s place as map coordinates, rounded to about 1 km, which can come from where a photo was taken" (curly apostrophe, as the page uses).
- `AI_TERMS_VERSION` equals in `apps/api/app/core/ai_agreement.py` and `apps/web/src/lib/aiPage.ts`; value = UTC ship date.

## Review Focus

- A point that rounds to negative zero (e.g. -0.004) is sent as `0.00`, not `-0.00`.
- Points exactly on a half (e.g. 47.605) round to a 2-decimal value either way; no crash, no extra decimals.
- Archive and forecast requests both round (both go through the same params).

---

### Task 1: Round in `fetch_daily`

**Files:** Modify `apps/api/app/workers/open_meteo.py`; Test `apps/api/tests/unit/test_open_meteo.py`

- [ ] Step 1: Add `test_fetch_daily_sends_coordinates_rounded_to_about_1_km` (asserts params `latitude == "47.61"`, `longitude == "-122.33"` for 47.6062, -122.3321, for both an archive and a forecast date) and `test_fetch_daily_never_sends_negative_zero` (-0.004, 0.004 → `"0.00"`, `"0.00"`).
- [ ] Step 2: Run `pytest tests/unit/test_open_meteo.py -q`. Expected: the two new tests FAIL (`47.606200 != 47.61`).
- [ ] Step 3: Add `_coordinate(x: float) -> str` returning `f"{round(x, 2) + 0.0:.2f}"`; use it for both params.
- [ ] Step 4: Run the file again. Expected: all pass.
- [ ] Step 5: Commit.

### Task 2: Page text, terms date, docs

**Files:** Modify `apps/web/src/lib/aiPage.ts`, `apps/web/src/app/ai/__tests__/page.test.tsx`, `apps/api/app/core/ai_agreement.py` (only if the ship date differs), `design/08-security-privacy.md`, `POC_PHASE2_TODO.md`

- [ ] Step 1: In the page test's "names the weather service" case, expect text to contain "rounded to about 1 km".
- [ ] Step 2: Run `npx jest src/app/ai` . Expected: FAIL on the new expectation.
- [ ] Step 3: Change the Open-Meteo line as in Global Constraints.
- [ ] Step 4: Run again. Expected: PASS. Run `pytest tests/unit -q -k "ai_terms or agreement"` for the version-equality test. Expected: PASS.
- [ ] Step 5: design/08: one paragraph after the town-name paragraph on the weather getting rounded coordinates. Tracker row 114 → built. Commit.
