#!/usr/bin/env python3
"""Make apps/api/app/services/ordinary_words.txt, the word check's list (row 169).

Usage: python3 scripts/build_ordinary_words.py en_US.txt Copyright
Both files: https://github.com/en-wl/wordlist-diff, tag rel-2026.02.25. To take a newer
release, change RELEASE and SHA256, and run the API unit tests.
"""

import hashlib
import re
import sys
from pathlib import Path

RELEASE = "rel-2026.02.25"
SHA256 = "4ff7e0b6d86763e1e042ffd746e94cdf4432618702deac303a1669e2a838db04"
OUT = Path(__file__).resolve().parents[1] / "apps/api/app/services/ordinary_words.txt"


def main(words_file: str, copyright_file: str) -> None:
    raw = Path(words_file).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        sys.exit(f"{words_file} is not the en_US.txt of {RELEASE}")
    source = set(raw.decode("utf-8").split())
    # A word the source also has with a capital ("Grace") may be a name: left out.
    kept = sorted(
        w
        for w in source
        if re.fullmatch(r"[a-z]{3,}|[a-z]+'[a-z]+", w)
        and not w.endswith("'s")
        and w[0].upper() + w[1:] not in source
    )
    # The licence: the notice goes with every copy. The part after === is about other lists.
    notice = Path(copyright_file).read_text(encoding="utf-8").split("\n===\n")[0].strip()
    head = [
        "Ordinary English words, without those that are also names. Made by",
        f"scripts/build_ordinary_words.py from en_US.txt, {RELEASE},",
        "https://github.com/en-wl/wordlist-diff. Don't edit by hand.",
        "",
        *notice.splitlines(),
    ]
    lines = [f"# {line}".rstrip() for line in head] + kept
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(kept)} words, {OUT.stat().st_size} bytes: {OUT}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
