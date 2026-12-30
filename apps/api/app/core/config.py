from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    env: str = "dev"
    # Opt-in for the dev mailbox route (browser tests); only the e2e compose sets it.
    dev_mailbox: bool = False
    # Opt-in for choosing the special days' date in a request header (app/core/dev_clock.py),
    # for browser tests; only the e2e compose sets it. Read it through `dev_clock_on`.
    dev_clock: bool = False
    secret_key: str  # JWT signing secret (HS256)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    # Database
    database_url: str  # postgresql+asyncpg://...
    database_url_sync: str  # postgresql://... (for alembic)

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Celery
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    # Photo storage: any S3-compatible server (Garage since tracker row 41). These
    # defaults match the dev Garage in docker-compose.yml, reached from the host.
    s3_endpoint_url: str = "http://localhost:3900"
    s3_access_key: str = "perfectday-dev"
    s3_secret_key: str = "perfectday-dev-secret-0001"  # noqa: S105  # dev only
    s3_bucket_photos: str = "photos"
    s3_region: str = "us-east-1"

    # Master secret for photo + oauth token encryption (AES-256-GCM)
    master_secret: str  # hex-encoded 32 bytes
    oauth_token_secret: str  # separate secret for oauth token encryption

    # Google OAuth
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/v1/integrations/google/callback"

    # Anthropic
    anthropic_api_key: str = ""
    # Model that writes drafts. No date suffix. A weekly task warns when this
    # id disappears from the API or a newer Opus exists; changing it is a
    # manual step followed by `make test-live`. The request sets effort and a
    # refusal fallback, which models before Opus 5 may reject.
    anthropic_model: str = "claude-opus-5-6"

    # Gemini (optional — used as LLM fallback when Anthropic fails)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # Local AI gateway (tracker row 28): Andrew's LiteLLM, tried before Anthropic when
    # the admin panel's switch is on. Empty URL means not set up. The key is LiteLLM's
    # master key: never logged, never shown. Set on the NUC with
    # `15-update-config.sh --llm-gateway`.
    llm_gateway_url: str = ""
    llm_gateway_key: str = ""

    # CORS
    cors_origins: list[str] = ["http://localhost:3000"]

    # Email (row 127, Resend). Empty key means the log sender: nothing leaves the box.
    resend_api_key: str = ""
    resend_api_url: str = "https://api.resend.com/emails"
    email_from: str = "Perfect Day <no-reply@perfectday.andrewlass.com>"
    web_base_url: str = "http://localhost:3000"  # links in emails to the web app
    api_base_url: str = "http://localhost:8000"  # one-click unsubscribe endpoint
    email_daily_cap: int = 90  # Resend free plan allows 100 a day

    # Phone notices (web push): the P-256 private key that names us to the browser makers'
    # push services (RFC 8292), 64 hex characters. 40-update.sh makes it once and keeps it.
    # Empty or unusable: the feature is hidden and nothing is sent.
    vapid_private_key: str = ""

    # GIFs in comments (row 149): our key at KLIPY. Browsers use it, so signed-in people can read
    # it. Empty: no GIF button, and the GIFs in old comments can't be shown.
    klipy_app_key: str = ""

    # Rate limiting
    rate_limit_default: str = "100/minute"
    rate_limit_auth: str = "10/minute"

    # Weather enrichment (Open-Meteo, no API key required)
    weather_enabled: bool = True
    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_archive_url: str = "https://archive-api.open-meteo.com/v1/archive"
    open_meteo_timeout_seconds: int = 30

    # Offline town list for naming photo places (row 89; GeoNames, CC BY 4.0).
    # Refreshed once older than this many days; 0 turns refreshing off.
    place_list_max_age_days: int = 30
    place_list_dir: str = "/app/data/geonames"  # the copy shipped in the image
    place_list_url: str = "https://download.geonames.org/export/dump/"

    # Logs (row 115): whole days of log lines kept in the logs database; below 1 is
    # refused and 90 kept. The prune's connection (pd_log_pruner) is set on the NUC
    # only, by docker-compose.nuc.yml; empty here, so dev and CI prune nothing.
    log_retention_days: int = 90
    logs_prune_database_url: str = ""

    # Performance telemetry (row 81): sent to this OpenTelemetry collector (OTLP over
    # HTTP, e.g. http://telemetry:4318). Empty means off: no exporter, nothing sent.
    otel_exporter_otlp_endpoint: str = ""
    # Share of traces kept, 0 to 1. Anything else keeps them all.
    otel_traces_sample_ratio: float = 1.0

    @property
    def dev_clock_on(self) -> bool:
        return self.dev_clock and self.env in ("dev", "test") and not self.resend_api_key

    @field_validator("otel_traces_sample_ratio", mode="before")
    @classmethod
    def _sample_ratio_or_all(cls, v: object) -> object:
        """A typo must not stop every service from starting: keep every trace instead."""
        try:
            ratio = float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 1.0
        return ratio if 0.0 <= ratio <= 1.0 else 1.0

    @field_validator("log_retention_days", mode="before")
    @classmethod
    def _retention_days_or_default(cls, v: object) -> object:
        """A typo must not stop every service from starting: anything that isn't a whole
        number keeps 90 (the prune also refuses values below 1)."""
        if isinstance(v, str):
            try:
                return int(v.strip())
            except ValueError:
                return 90
        return v

    @field_validator("master_secret", "oauth_token_secret")
    @classmethod
    def validate_hex_32(cls, v: str) -> str:
        try:
            b = bytes.fromhex(v)
        except ValueError as e:
            raise ValueError("must be hex-encoded") from e
        if len(b) != 32:
            raise ValueError("must be exactly 32 bytes (64 hex chars)")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # pydantic-settings loads fields from env/.env
