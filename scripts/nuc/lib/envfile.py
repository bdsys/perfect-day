#!/usr/bin/env python3
"""Read and change one setting in an env file (KEY=value lines), safely.

Usage:
  envfile.py get <file> <KEY>             print the value (exit 3 absent, 4 duplicated)
  envfile.py set <file> <KEY> <VALUE>     replace the live line, or append one
  envfile.py ensure <file> <KEY> hex32    add a generated value only if KEY is absent
  envfile.py ensure-value <file> <KEY> <VALUE>  add KEY=VALUE only if KEY is absent
  envfile.py unset <file> <KEY>           remove the live line (no-op if absent)
  envfile.py set-if-equals <file> <KEY> <OLD> <NEW>  replace the value only if it is exactly OLD
  envfile.py ensure-origin <file> <KEY> <FROM_KEY>   add KEY=<the https origin in FROM_KEY> if absent
  envfile.py replace-comment <file> <OLD> <NEW>      replace the comment line exactly OLD with NEW
  envfile.py set-from-stdin [--no-backup] <file>  set each KEY=VALUE line read from standard input

Every change writes through symlinks to the real file (on the NUC, ./.env and
apps/api/.env are symlinks to /etc/perfect-day/app.env; replacing a symlink with
a plain file would split the config), keeps its mode and owner, and first copies
it to <real file>.bak-<UTC timestamp>. Commented lines are never touched.

`ensure` never prints the value: it says "KEY generated" or "KEY kept". `ensure-value`
says "KEY added" or "KEY kept", never the value (a setting a release needs that an
older install lacks; an existing value, perhaps changed by hand, is never replaced). `get` is
for settings that are not secret (the storage address); scripts that read a
secret with it keep the value in a variable and never echo it.

`set-if-equals` moves a setting off an old default and leaves any other value alone
(row 127: EMAIL_FROM from the old template's sender); it never prints either value.
`ensure-origin` adds a URL setting worked out from another one: FROM_KEY holds a URL or
a JSON list of them (CORS_ORIGINS), and the first https:// one's scheme and host are
used. It exits 3 if FROM_KEY is absent, 4 if duplicated, 5 if it holds no https URL.
`replace-comment` rewords a comment a release left behind (the old template's SendGrid
heading). OLD and NEW must both be comments ("#..."), so it can never change a setting;
it exits 2 otherwise. Absent OLD changes nothing.

`set-from-stdin` is `set` for secrets (row 81, the Grafana Cloud token): the values come
on standard input, never on a command line, where any local user could read them. Every
line is KEY=VALUE (blank lines are skipped); all of them are set in one write, with one
backup (none with --no-backup: grafana.env keeps no copy of an old token). It prints
the names, never the values. It exits 2 for a line that is not
KEY=VALUE, a key given twice or no lines at all, and 4 for a key the file sets twice;
nothing changes then.

Tracker row 41 (the Garage switch). Standard library only: runs on the NUC host.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
from datetime import UTC, datetime
from urllib.parse import urlsplit

GENERATORS = {"hex32": lambda: secrets.token_hex(32)}


def _live_indexes(lines: list[str], key: str) -> list[int]:
    return [
        i
        for i, line in enumerate(lines)
        if not line.lstrip().startswith("#") and line.split("=", 1)[0].strip() == key
    ]


def _read(path: str) -> list[str]:
    with open(path, encoding="utf-8") as fh:
        return fh.read().splitlines()


def _write(path: str, lines: list[str], *, backup_first: bool = True) -> str | None:
    """Replace the real file's content, keeping mode and owner; return the backup path."""
    real = os.path.realpath(path)
    stamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = f"{real}.bak-{stamp}" if backup_first else None
    if backup:
        shutil.copy2(real, backup)  # copy2 keeps the mode
    st = os.stat(real)
    tmp = f"{real}.tmp-{stamp}"
    # Created 0600 so the content is never readable by others, even for a moment.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.chmod(tmp, st.st_mode & 0o7777)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass  # not root: the owner is already ours
        os.replace(tmp, real)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return backup


def cmd_get(path: str, key: str) -> int:
    lines = _read(path)
    idx = _live_indexes(lines, key)
    if not idx:
        print(f"{key} is not set in {path}", file=sys.stderr)
        return 3
    if len(idx) > 1:
        print(f"{key} is set {len(idx)} times in {path}; fix the file by hand", file=sys.stderr)
        return 4
    print(lines[idx[0]].split("=", 1)[1])
    return 0


def cmd_set(path: str, key: str, value: str) -> int:
    lines = _read(path)
    idx = _live_indexes(lines, key)
    if len(idx) > 1:
        print(f"{key} is set {len(idx)} times in {path}; nothing changed", file=sys.stderr)
        return 4
    if idx:
        lines[idx[0]] = f"{key}={value}"
    else:
        lines.append(f"{key}={value}")
    _write(path, lines)
    print(f"{key} set in {os.path.realpath(path)}")
    return 0


def cmd_ensure(path: str, key: str, generator: str) -> int:
    if generator not in GENERATORS:
        print(f"unknown generator {generator!r}; known: {', '.join(GENERATORS)}", file=sys.stderr)
        return 2
    lines = _read(path)
    idx = _live_indexes(lines, key)
    if idx:
        print(f"{key} kept")
        return 0
    lines.append(f"{key}={GENERATORS[generator]()}")
    _write(path, lines)
    print(f"{key} generated")
    return 0


def cmd_ensure_value(path: str, key: str, value: str) -> int:
    lines = _read(path)
    if _live_indexes(lines, key):
        print(f"{key} kept")
        return 0
    lines.append(f"{key}={value}")
    _write(path, lines)
    print(f"{key} added")
    return 0


def cmd_unset(path: str, key: str) -> int:
    lines = _read(path)
    idx = _live_indexes(lines, key)
    if not idx:
        print(f"{key} was not set")
        return 0
    if len(idx) > 1:
        print(f"{key} is set {len(idx)} times in {path}; nothing changed", file=sys.stderr)
        return 4
    del lines[idx[0]]
    _write(path, lines)
    print(f"{key} removed from {os.path.realpath(path)}")
    return 0


def cmd_set_if_equals(path: str, key: str, old: str, new: str) -> int:
    lines = _read(path)
    idx = _live_indexes(lines, key)
    if not idx:
        print(f"{key} was not set")
        return 0
    if len(idx) > 1:
        print(f"{key} is set {len(idx)} times in {path}; nothing changed", file=sys.stderr)
        return 4
    if lines[idx[0]].split("=", 1)[1] != old:
        print(f"{key} kept")
        return 0
    lines[idx[0]] = f"{key}={new}"
    _write(path, lines)
    print(f"{key} replaced")
    return 0


def _https_origin(value: str) -> str | None:
    """The first https:// URL's scheme and host in a URL or a JSON list of URLs."""
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = value
    candidates = parsed if isinstance(parsed, list) else [parsed]
    for item in candidates:
        if not isinstance(item, str):
            continue
        parts = urlsplit(item.strip())
        if parts.scheme == "https" and parts.hostname and " " not in parts.netloc:
            return f"https://{parts.netloc}"
    return None


def cmd_ensure_origin(path: str, key: str, from_key: str) -> int:
    lines = _read(path)
    if _live_indexes(lines, key):
        print(f"{key} kept")
        return 0
    src = _live_indexes(lines, from_key)
    if not src:
        print(f"{from_key} is not set in {path}; {key} not added", file=sys.stderr)
        return 3
    if len(src) > 1:
        print(f"{from_key} is set {len(src)} times in {path}; {key} not added", file=sys.stderr)
        return 4
    origin = _https_origin(lines[src[0]].split("=", 1)[1])
    if origin is None:
        print(f"{from_key} holds no https:// address; {key} not added", file=sys.stderr)
        return 5
    lines.append(f"{key}={origin}")
    _write(path, lines)
    print(f"{key} added from {from_key}")
    return 0


def cmd_replace_comment(path: str, old: str, new: str) -> int:
    if not old.startswith("#") or not new.startswith("#"):
        print("replace-comment changes comment lines only (both must start with #)",
              file=sys.stderr)
        return 2
    lines = _read(path)
    idx = [i for i, line in enumerate(lines) if line == old]
    if not idx:
        print("comment not present")
        return 0
    for i in idx:
        lines[i] = new
    _write(path, lines)
    print("comment replaced")
    return 0


def cmd_set_from_stdin(path: str, backup_first: bool = True) -> int:
    values: dict[str, str] = {}
    for raw in sys.stdin.read().splitlines():
        if not raw.strip():
            continue
        key, sep, value = raw.partition("=")
        key = key.strip()
        if not sep or not key.isidentifier() or not key.isascii():
            print("every line must be KEY=VALUE; nothing changed", file=sys.stderr)
            return 2
        if key in values:
            print(f"{key} given twice; nothing changed", file=sys.stderr)
            return 2
        values[key] = value
    if not values:
        print("no KEY=VALUE lines on standard input; nothing changed", file=sys.stderr)
        return 2
    lines = _read(path)
    for key, value in values.items():
        idx = _live_indexes(lines, key)
        if len(idx) > 1:
            print(f"{key} is set {len(idx)} times in {path}; nothing changed", file=sys.stderr)
            return 4
        if idx:
            lines[idx[0]] = f"{key}={value}"
        else:
            lines.append(f"{key}={value}")
    _write(path, lines, backup_first=backup_first)
    print(f"{', '.join(values)} set in {os.path.realpath(path)}")
    return 0


def main(argv: list[str]) -> int:
    commands = {
        "get": (cmd_get, 2),
        "set": (cmd_set, 3),
        "ensure": (cmd_ensure, 3),
        "ensure-value": (cmd_ensure_value, 3),
        "unset": (cmd_unset, 2),
        "set-if-equals": (cmd_set_if_equals, 4),
        "ensure-origin": (cmd_ensure_origin, 3),
        "replace-comment": (cmd_replace_comment, 3),
        "set-from-stdin": (cmd_set_from_stdin, 1),
    }
    if argv[1:3] == ["set-from-stdin", "--no-backup"] and len(argv) == 4:
        if not os.path.isfile(argv[3]):
            print(f"{argv[3]}: no such file", file=sys.stderr)
            return 2
        return cmd_set_from_stdin(argv[3], backup_first=False)
    if len(argv) < 2 or argv[1] not in commands or len(argv) - 2 != commands[argv[1]][1]:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    func, _ = commands[argv[1]]
    if not os.path.isfile(argv[2]):
        print(f"{argv[2]}: no such file", file=sys.stderr)
        return 2
    return func(*argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
