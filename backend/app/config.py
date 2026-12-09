"""Runtime configuration loaded from ``MH_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=Path("./data"))
    db_path: Path | None = None

    hub_port: int = 8080
    ingest_port: int = 8081
    metrics_port: int = 9090
    host: str = "0.0.0.0"

    log_level: str = "info"
    debug: bool = False
    admin_token: str | None = None

    body_limit_bytes: int = 1024 * 1024
    max_json_depth: int = 32
    max_observations_per_event: int = 100
    max_series_per_metric: int = 5000
    max_series_global: int = 50000
    max_labels_per_metric: int = 16
    max_label_length: int = 128
    token_grace_seconds_default: int = 86400
    token_grace_seconds_max: int = 7 * 86400

    event_retention_days: int = 7
    payload_retention_hours: int = 24
    observation_retention_days: int = 7
    error_retention_days: int = 7
    audit_retention_days: int = 180
    cleanup_interval_seconds: int = 600

    backup_enabled: bool = False
    backup_hour: int = 3
    backup_retention: int = 7

    version: str = "0.1.0"
    revision: str = "dev"

    @property
    def database_file(self) -> Path:
        return (self.db_path or self.data_dir / "metrics_hub.db").resolve()

    @property
    def max_body_bytes(self) -> int:
        return self.body_limit_bytes

    @property
    def max_payload_depth(self) -> int:
        return self.max_json_depth

    @property
    def token_default_grace_seconds(self) -> int:
        return self.token_grace_seconds_default


@lru_cache
def get_settings() -> Settings:
    return Settings()
