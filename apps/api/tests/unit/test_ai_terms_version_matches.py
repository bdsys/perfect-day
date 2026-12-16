"""The agreement version is the same on the server and the web page (rows 95 and 112).

It is both the version an account agrees to and the "Last changed" date of the public
"What we do with AI" page, so the two copies must never drift.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.ai_agreement import AI_TERMS_VERSION

AI_PAGE = Path(__file__).resolve().parents[3] / "web" / "src" / "lib" / "aiPage.ts"


def test_web_and_api_agree_on_the_version():
    match = re.search(r"export const AI_TERMS_VERSION = '([^']+)'", AI_PAGE.read_text())
    assert match, f"AI_TERMS_VERSION not found in {AI_PAGE}"
    assert match.group(1) == AI_TERMS_VERSION


def test_version_is_a_date():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", AI_TERMS_VERSION)
