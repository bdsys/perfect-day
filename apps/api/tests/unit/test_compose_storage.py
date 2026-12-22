"""The compose files wire photo storage the way the Garage design says (tracker row 41).

These read the files only; nothing is started.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[4]
COMPOSE_FILES = sorted(REPO.glob("docker-compose*.yml"))


def _services() -> dict:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]


def test_garage_image_pinned():
    assert _services()["garage"]["image"] == "dxflrs/garage:v2.6.0"


def test_garage_admin_port_never_published():
    """Since v2.6.0 Garage also serves a web admin page on its admin API port (3903).
    It stays reachable only inside the compose network: no compose file publishes it."""
    for path in COMPOSE_FILES:
        services = yaml.safe_load(path.read_text()).get("services") or {}
        ports = (services.get("garage") or {}).get("ports") or []
        assert not any("3903" in str(port) for port in ports), path.name


def test_garage_health_check_needs_no_shell():
    assert _services()["garage"]["healthcheck"]["test"] == ["CMD", "/garage", "status"]


def test_app_storage_address_is_config():
    services = _services()
    garage_env = services["garage"]["environment"]
    pairs = {
        "S3_ACCESS_KEY": "GARAGE_DEFAULT_ACCESS_KEY",
        "S3_SECRET_KEY": "GARAGE_DEFAULT_SECRET_KEY",
        "S3_BUCKET_PHOTOS": "GARAGE_DEFAULT_BUCKET",
    }
    for name in ("api", "worker", "beat"):
        env = services[name]["environment"]
        assert env["S3_ENDPOINT_URL"] == "${S3_ENDPOINT_URL:-http://garage:3900}", name
        for app_key, garage_key in pairs.items():
            assert app_key in env, (name, app_key)
            assert env[app_key] == garage_env[garage_key], (name, app_key)


def test_app_does_not_wait_on_storage():
    depends = _services()["api"].get("depends_on", {})
    assert "minio" not in depends
    assert "garage" not in depends


def test_no_public_endpoint():
    for path in COMPOSE_FILES:
        assert "S3_PUBLIC_ENDPOINT_URL" not in path.read_text(), path.name


def test_garage_toml_has_no_secret():
    cfg = tomllib.loads((REPO / "deploy/garage/garage.toml").read_text())
    for secret in ("rpc_secret", "admin_token", "metrics_token"):
        assert secret not in cfg
    # Row 62: the admin API is on for the admin panel, with its token only in the
    # environment (GARAGE_ADMIN_TOKEN), never in this committed file.
    # Row 81: plus metrics_require_token = false, so the telemetry collector can scrape
    # /metrics without a token; a flag, not a secret.
    assert cfg["admin"] == {"api_bind_addr": "[::]:3903", "metrics_require_token": False}
    assert cfg["db_engine"] == "sqlite"
    assert cfg["compression_level"] == "none"
    assert cfg["replication_factor"] == 1
    assert cfg["metadata_fsync"] is True
    assert cfg["data_fsync"] is True
    assert cfg["s3_api"]["s3_region"] == "us-east-1"
    assert cfg["s3_api"]["api_bind_addr"] == "[::]:3900"


def test_no_minio_anywhere():
    # Row 41 release 2 (2026-11-19): the NUC moved to Garage on 2026-11-18 and MinIO
    # is gone. No compose file may define, start or name it again.
    for path in COMPOSE_FILES:
        assert "minio" not in path.read_text().lower(), path.name


def test_app_does_not_wait_on_garage():
    assert "garage" not in _services()["api"].get("depends_on", {})


def test_postgres_logs_no_error_lines():
    """Row 78: Postgres's own log would print a failing row's values (its DETAIL line and
    data errors' first lines); the app logs every database error it meets, scrubbed."""
    assert "log_min_messages=log" in _services()["postgres"]["command"]
