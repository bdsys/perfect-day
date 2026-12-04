"""Error text is never logged or saved raw (tracker row 78): pass the error itself to the
logger (`error=e`, scrubbed in production) and save `safe_error_text(e)`."""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"


def test_no_str_e_left():
    pattern = re.compile(r"""error=str\(|"detail":\s*str\(|error_msg\s*=\s*str\(""")
    hits = [
        f"{path.relative_to(APP)}:{n}"
        for path in APP.rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []
