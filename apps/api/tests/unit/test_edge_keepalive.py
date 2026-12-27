"""Caddy must drop an idle backend connection before the backend does.

If the backend closes first, Caddy can send a save on a connection that has just closed.
Caddy does not retry a POST, so the visitor gets a 502. The story, the numbers and how to
revisit the choice: design/edge-keepalive.md.
"""

import inspect
import re
from pathlib import Path

import uvicorn

REPO = Path(__file__).resolve().parents[4]
TEMPLATE = REPO / "deploy" / "caddy" / "Caddyfile.tmpl"
# Node's own default (5 s); it then waits 1 s more before closing (measured, see the doc).
NODE_KEEP_ALIVE_SECONDS = 5.0
MARGIN_SECONDS = 1.5


def _caddy_keepalive(upstream: str) -> float:
    block = re.search(
        rf"reverse_proxy {re.escape(upstream)} \{{\n(.*?)\n\t\t\}}", TEMPLATE.read_text(), re.S
    )
    assert block, f"no reverse_proxy block for {upstream}"
    found = re.search(r"^\s*keepalive (\d+)s$", block.group(1), re.M)
    assert found, f"{upstream}: no `keepalive <n>s` in its reverse_proxy block"
    return float(found.group(1))


def _settings_text() -> str:
    files = [
        *REPO.glob("docker-compose*.yml"),
        REPO / "apps" / "api" / "Dockerfile",
        REPO / "apps" / "web" / "Dockerfile",
    ]
    return "\n".join(f.read_text() for f in files)


def test_caddy_gives_up_on_an_idle_api_connection_before_uvicorn_does() -> None:
    limits = [float(n) for n in re.findall(r"--timeout-keep-alive[ =](\d+)", _settings_text())]
    if not limits:
        limits = [float(inspect.signature(uvicorn.Config).parameters["timeout_keep_alive"].default)]
    assert _caddy_keepalive("api:8000") <= min(limits) - MARGIN_SECONDS


def test_caddy_gives_up_on_an_idle_web_connection_before_next_does() -> None:
    # Next's standalone server reads KEEP_ALIVE_TIMEOUT (milliseconds).
    found = re.findall(r"KEEP_ALIVE_TIMEOUT\W+(\d+)", _settings_text())
    limits = [int(n) / 1000 for n in found] or [NODE_KEEP_ALIVE_SECONDS]
    assert _caddy_keepalive("web:3000") <= min(limits) - MARGIN_SECONDS


def _caddy_redactions() -> list[list[tuple[str, str]]]:
    """The (pattern, replacement) pairs of each `request>uri multi_regexp` block, in order."""
    blocks = re.findall(r"request>uri multi_regexp \{\n(.*?)\n\t+\}", TEMPLATE.read_text(), re.S)
    return [re.findall(r"regexp (\S+) (\S+)", b) for b in blocks]


def _apply_caddy(rules: list[tuple[str, str]], uri: str) -> str:
    for pattern, replacement in rules:
        uri = re.sub(pattern, re.sub(r"\$\{(\d)\}", r"\\\1", replacement), uri)
    return uri


def test_caddy_logs_no_link_secrets_in_either_access_log_block() -> None:
    blocks = _caddy_redactions()
    assert len(blocks) == 2 and blocks[0] == blocks[1]
    for rules in blocks:
        assert _apply_caddy(rules, "/confirm/abc") == "/confirm/[redacted]"
        assert _apply_caddy(rules, "/reset/abc?x=1") == "/reset/[redacted]?x=1"
        assert _apply_caddy(rules, "/restore/abc?x=1") == "/restore/[redacted]?x=1"
        assert _apply_caddy(rules, "/unsubscribe?u=1&t=2") == "/unsubscribe?[redacted]"
        api_uri = _apply_caddy(rules, "/v1/email/unsubscribe?u=1&t=2")
        assert api_uri == "/v1/email/unsubscribe?[redacted]"
        assert _apply_caddy(rules, "/p/abc") == "/p/[redacted]"
