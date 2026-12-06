"""Review finding P-6: no image on the NUC follows a floating `latest` tag.

`latest` moves without a release anyone read, and a rebuilt NUC would pull whatever it
points at then. Images the dev profile alone uses (pgadmin) are exempt.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[4]


def _production_images() -> dict[str, str]:
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    return {
        name: svc["image"]
        for name, svc in services.items()
        if "image" in svc and svc.get("profiles", ["nuc"]) != ["dev"]
    }


def test_no_production_image_follows_latest():
    for name, image in _production_images().items():
        assert ":" in image.split("@")[0].rsplit("/", 1)[-1], f"{name}: {image} has no tag"
        assert not re.search(r":latest(@|$)", image), f"{name}: {image} follows latest"


def test_the_ddns_updater_is_pinned_to_the_image_it_ran_on_2026_12_05():
    # The digest the NUC was running (index of release 2.1.2, built 2026-05-18): the
    # tag 2.1.2 was re-pushed since, so only the digest names that exact image.
    image = _production_images()["cloudflare-ddns"]
    assert image == (
        "timothyjmiller/cloudflare-ddns:2.1.2"
        "@sha256:37c99677e997710c1bbe9d74c93f2e3b8de3457a5ca6e28643e251b38ed05311"
    )
