"""Centralised configuration. Every setting is read here and nowhere else.

Values come from environment variables prefixed ``AUDITOR_AI_`` or from a local
``.env`` file (never committed; see ``.env.example``). Secrets use
``SecretStr`` so they do not appear in reprs or logs.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_prefix="AUDITOR_AI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # The product's display name. This is the ONLY place it is defined;
    # see "Renaming the project" in CLAUDE.md.
    app_name: str = "Auditor AI"

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    taxonomy_dir: Path = Path("taxonomies")
    private_data_dir: Path = Path("data/private")
    llm_api_key: SecretStr | None = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once."""
    return Settings()
