"""Say when a line in apps/api/pip-audit-accepted.txt can go (CI's security scan).

A line there tells pip-audit to ignore a known vulnerability that had no fixed release
and was judged not to reach the app. Nothing else would remind us once a fix ships
(Dependabot does not update the API's lock), so this reports each accepted ID:

- still needed: the lock has the newest stable release on PyPI, or the fix pip-audit
  lists is not out yet;
- time to act (exit 1; with --warn a GitHub warning naming the line, exit 0): a newer
  stable release is out and no listed fix is newer than it, or pip-audit no longer finds
  the ID at all (the lock moved past it).

CI runs it with --warn: Security scan is required on main, and a reminder must never
stop every merge (Andrew, 2026-12-22). PyPI being unreadable is a warning, never a
failure; unreadable pip-audit output exits 2 in either mode.

    accepted_vulns.py ACCEPTED_FILE AUDIT_JSON [--pypi-dir DIR] [--warn]

AUDIT_JSON is `pip-audit -f json` run without --ignore-vuln. --pypi-dir reads
<DIR>/<name>.json in place of https://pypi.org/pypi/<name>/json (for tests).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

PYPI = "https://pypi.org/pypi/{}/json"
_STABLE = re.compile(r"^\d+(\.\d+)*$")  # 13.1.0; never 13.1.0rc1, .dev0 or .post1


def _key(version: str) -> tuple[int, ...]:
    parts = [int(p) for p in version.split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def accepted_ids(path: Path) -> list[str]:
    ids = []
    for line in path.read_text().splitlines():
        word = line.split(maxsplit=1)[0] if line.strip() else ""
        if word and not word.startswith("#"):
            ids.append(word)
    return ids


def findings(audit: dict) -> dict[str, tuple[str, str, list[str]]]:
    """Each vulnerability ID and alias: (package, locked version, fix versions)."""
    out: dict[str, tuple[str, str, list[str]]] = {}
    for dep in audit["dependencies"]:
        for vuln in dep.get("vulns") or []:
            found = (dep["name"], dep["version"], list(vuln.get("fix_versions") or []))
            for vid in [vuln["id"], *(vuln.get("aliases") or [])]:
                out[vid] = found
    return out


def newest_stable(name: str, pypi_dir: Path | None) -> str | None:
    """The newest stable, unyanked release on PyPI; None if PyPI can't be read."""
    try:
        if pypi_dir is not None:
            data = json.loads((pypi_dir / f"{name.lower()}.json").read_text())
        else:
            with urllib.request.urlopen(PYPI.format(name), timeout=30) as resp:
                data = json.load(resp)
        releases = data["releases"]
    except (OSError, ValueError, KeyError):
        return None
    stable = [
        v
        for v, files in releases.items()
        if _STABLE.match(v) and files and not all(f.get("yanked") for f in files)
    ]
    return max(stable, key=_key) if stable else None


def check(
    ids: list[str],
    found: dict,
    pypi_dir: Path | None,
    accepted: str,
    warn: bool = False,
) -> int:
    if not ids:
        print("pip-audit-accepted: nothing accepted")
        return 0
    stale = 0

    def can_go(vid: str, text: str) -> None:
        nonlocal stale
        stale += 1
        if warn:
            print(f"::warning title={accepted}: {vid} can come off the list::{text}")
        else:
            print(text)

    for vid in ids:
        if vid not in found:
            can_go(
                vid,
                f"{vid}: pip-audit no longer finds it. Remove this line from {accepted}.",
            )
            continue
        name, locked, fixes = found[vid]
        newest = newest_stable(name, pypi_dir)
        if newest is None:
            print(f"{vid}: WARNING: can't read PyPI for {name}; not checked this time")
            continue
        if _key(newest) <= _key(locked):
            print(f"{vid}: still needed ({name} {locked} is the newest release)")
            continue
        fixed = [f for f in fixes if _STABLE.match(f)]
        if fixed and min(_key(f) for f in fixed) > _key(newest):
            print(
                f"{vid}: still needed (its fix, {min(fixed, key=_key)}, isn't out yet)"
            )
            continue
        can_go(
            vid,
            f"{vid}: {name} {newest} is out (the lock has {locked}). Upgrade the lock, rerun"
            f" pip-audit and remove this line from {accepted} if it no longer finds {vid}.",
        )
    return 1 if stale and not warn else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("accepted", type=Path)
    p.add_argument("audit_json", type=Path)
    p.add_argument("--pypi-dir", type=Path)
    p.add_argument(
        "--warn", action="store_true", help="a line that can go warns, exit 0"
    )
    a = p.parse_args(argv)
    try:
        found = findings(json.loads(a.audit_json.read_text()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"can't read pip-audit's JSON ({a.audit_json}): {exc}", file=sys.stderr)
        return 2
    return check(accepted_ids(a.accepted), found, a.pypi_dir, a.accepted.name, a.warn)


if __name__ == "__main__":
    sys.exit(main())
