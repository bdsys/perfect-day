"""Settings only the admin service reads (tracker row 62)."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class AdminSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Comma-separated CIDRs. Empty refuses everyone: fail closed. On the NUC,
    # 40-update.sh sets the NUC's own subnet.
    admin_allowed_networks: str = ""
    # Refused even inside the allowed networks: everything the FortiGate forwards from
    # the internet arrives from this address (policy 35 has NAT on).
    fortigate_lan_ip: str = ""
    # The edge container (Caddy) by its compose name: the only peer whose X-Forwarded-For
    # the network lock believes. Empty where there is no edge (dev, tests).
    admin_edge_host: str = "edge"
    # The Cloudflare origin certificate's expiry; the FortiGate presents it, so the NUC
    # can't read it. Updated at renewal (deploy/cloudflare.md).
    origin_cert_not_after: date | None = None
    admin_status_dir: Path = Path("/var/log/perfect-day/status")
    garage_admin_url: str = "http://garage:3903"
    garage_admin_token: str = ""
    admin_api_url: str = "http://api:8000"
    admin_web_url: str = "http://web:3000"
    # The logs database, read only (pd_log_reader; tracker row 115). Set on the NUC by
    # docker-compose.nuc.yml; empty elsewhere: "Logs aren't collected here".
    logs_database_url: str = ""
    # Row 117: where the "Don't keep" log rules are written for Fluent Bit (a volume
    # shared with the logs service on the NUC). Empty elsewhere: nothing is written.
    log_rules_file: str = ""
    # Row 81: the telemetry collector's own HTTP server, e.g. http://telemetry:12345. Set
    # by 40-update.sh when Grafana Cloud is configured. Empty: the Performance data card
    # is not shown.
    admin_telemetry_url: str = ""
    # The 60-second loop behind Needs attention's "since" times (row 115). Tests turn
    # it off.
    admin_health_watch: bool = True
    # Row 171: the public GitHub repository whose `backlog` branch the Backlog page shows,
    # e.g. bdsys/perfect-day. Set on the NUC by docker-compose.nuc.yml. Empty elsewhere:
    # nothing is read, and the page says so.
    admin_backlog_repo: str = ""


@lru_cache
def get_admin_settings() -> AdminSettings:
    return AdminSettings()
