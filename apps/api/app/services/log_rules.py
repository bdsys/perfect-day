"""Log rules (tracker row 117): lines Andrew chose not to count, or not to keep.

A rule matches a log line when the line's message contains its text (case ignored) and,
when set, the line's service and severity are among the rule's. Two actions:

- `quiet` ("Don't count"): kept and shown with a "known" tag, but left out of the error
  count and the home page's Needs attention. Applied when reading (`quiet_sql`).
- `drop` ("Don't keep"): Fluent Bit drops matching lines before they are stored. The admin
  panel writes these rules to a file the collector rereads every minute (`rules_tsv`);
  saving one also deletes the stored lines it matches (`delete_sql`).

No regular expressions: a typo must not hide everything. Text is 3 to 200 characters, with
no tab or new line (the file is tab-separated, one rule a line).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ACTIONS = {"quiet": "Don't count", "drop": "Don't keep"}
SEVERITIES = ("critical", "error", "warning", "info", "debug")
# Our compose services and the NUC's own sources, as the Fluent Bit filter names them
# (deploy/fluent-bit/perfect-day.lua).
SERVICES = (
    "api", "worker", "beat", "web", "admin", "edge", "postgres", "redis", "garage",
    "cloudflare-ddns", "crowdsec", "nuc:kernel", "nuc:docker.service", "nuc:containerd.service",
    "nuc:perfect-day.service", "nuc:perfect-day-backup.service",
    "nuc:perfect-day-llm-gateway-attach.service", "nuc:perfect-day-watchdog-module.service",
)  # fmt: skip
MIN_TEXT = 3
MAX_TEXT = 200
TSV_HEADER = "# Perfect Day log rules: service, severities, text (row 117)\n"


@dataclass(frozen=True)
class Rule:
    action: str
    contains: str
    service: str = ""
    severities: tuple[str, ...] = ()


def matches(rule: Rule, service: str, severity: str, message: str) -> bool:
    if rule.service and rule.service != service:
        return False
    if rule.severities and severity not in rule.severities:
        return False
    return rule.contains.lower() in message.lower()


def validate_rule(action: str, contains: str, service: str, severities: Sequence[str]) -> list[str]:
    """Error messages for the form; empty when the rule is fine."""
    errors = []
    if action not in ACTIONS:
        errors.append("Choose Don't count or Don't keep.")
    if "\t" in contains or "\n" in contains or "\r" in contains:
        errors.append("Match can't hold a tab or a new line.")
    elif len(contains.strip()) < MIN_TEXT:
        errors.append(f"Match at least {MIN_TEXT} characters.")
    elif len(contains) > MAX_TEXT:
        errors.append(f"Match at most {MAX_TEXT} characters.")
    if service and service not in SERVICES:
        errors.append("Choose a service from the list.")
    if any(s not in SEVERITIES for s in severities):
        errors.append("Choose severities from the list.")
    return errors


def rules_tsv(rules: Iterable[Rule]) -> str:
    """The collector's file: drop rules only, text lowered (the Lua filter lowers the
    message once and finds the text as plain characters)."""
    out = [TSV_HEADER]
    for r in rules:
        if r.action == "drop":
            out.append(f"{r.service}\t{','.join(r.severities)}\t{r.contains.lower()}\n")
    return "".join(out)


def write_rules_file(path: str | Path, rules: Iterable[Rule]) -> None:
    """Write the collector's file atomically (a temporary file renamed over it), so
    Fluent Bit never reads half a file. Readable by the logs container (0644)."""
    target = Path(path)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".rules-", suffix=".tsv")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(rules_tsv(rules))
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _like(text: str) -> str:
    """`text` for ILIKE, its own % _ and \\ taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def match_sql(rules: Sequence[Rule], prefix: str = "r") -> tuple[str, dict[str, Any]]:
    """An SQL condition on `log_lines` true for a line any rule matches ("FALSE" for no
    rules). Every value is a bound parameter."""
    clauses = []
    params: dict[str, Any] = {}
    for i, r in enumerate(rules):
        name = f"{prefix}{i}"
        parts = [f"data->>'message' ILIKE :{name}t ESCAPE '\\'"]
        params[f"{name}t"] = _like(r.contains)
        if r.service:
            parts.append(f"data->>'service' = :{name}s")
            params[f"{name}s"] = r.service
        if r.severities:
            parts.append(f"data->>'severity' = ANY(:{name}v)")
            params[f"{name}v"] = list(r.severities)
        clauses.append("(" + " AND ".join(parts) + ")")
    return ("(" + " OR ".join(clauses) + ")" if clauses else "FALSE"), params
