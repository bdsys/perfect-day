"""The local AI gateway's network: only the two containers that call the AI join it (row 28)."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[4]


def _compose() -> dict:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text())


def test_only_api_and_worker_join_the_gateway_network():
    compose = _compose()
    assert compose["networks"]["llm-gateway"]["name"] == "perfect-day-llm-gateway"
    joined = {
        s for s, d in compose["services"].items() if "llm-gateway" in (d.get("networks") or [])
    }
    assert joined == {"api", "worker"}
    for s in ("api", "worker"):
        assert "default" in compose["services"][s]["networks"]


def test_admin_container_never_gets_the_gateway_key():
    """The admin container shares app.env, so the key is blanked for it explicitly."""
    env = _compose()["services"]["admin"]["environment"]
    assert env["LLM_GATEWAY_KEY"] == ""
