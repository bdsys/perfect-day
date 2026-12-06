"""The local AI gateway's network belongs to llm-hub, never to Perfect Day (row 28).

Andrew, 2026-12-06: Perfect Day is only a user of the gateway; the gateway is independent.
So Perfect Day's compose file names no gateway network (neither project needs the other to
start); scripts/nuc/llm-gateway-attach.sh attaches api and worker at run time instead.
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[4]


def _compose() -> dict:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text())


def test_compose_names_no_gateway_network():
    compose = _compose()
    names = {k for k in (compose.get("networks") or {})}
    names |= {(v or {}).get("name") for v in (compose.get("networks") or {}).values()}
    assert not {"llm-gateway", "perfect-day-llm-gateway", "llm-hub-clients"} & names
    for svc, d in compose["services"].items():
        nets = d.get("networks") or []
        assert not {"llm-gateway", "llm-hub-clients"} & set(nets), svc


def test_admin_container_never_gets_the_gateway_key():
    """The admin container shares app.env, so the key is blanked for it explicitly."""
    env = _compose()["services"]["admin"]["environment"]
    assert env["LLM_GATEWAY_KEY"] == ""
