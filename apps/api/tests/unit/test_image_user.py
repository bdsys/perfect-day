"""Tracker row 46: the API image (api, worker, beat, the admin CLI) runs as an
unprivileged user; only the admin panel keeps root, to read root-only status files."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[4]


def test_api_image_ends_as_an_unprivileged_user():
    dockerfile = (REPO / "apps/api/Dockerfile").read_text()
    users = re.findall(r"^USER\s+(\S+)", dockerfile, flags=re.M)
    assert users, "the image never sets USER, so it runs as root"
    assert users[-1] not in ("root", "0", "0:0")
    assert re.search(r"useradd\b.*--uid 10001", dockerfile)


def test_only_the_admin_panel_overrides_the_user():
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    assert services["admin"]["user"] == "0:0"
    for name in ("api", "worker", "beat"):
        assert "user" not in services[name], f"{name} must run as the image's user"
