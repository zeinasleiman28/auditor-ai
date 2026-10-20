"""Centralised configuration. Every setting is read here and nowhere else.

Values come from environment variables prefixed ``AUDITOR_AI_`` or from a local
``.env`` file (never committed; see ``.env.example``). Secrets use
``SecretStr`` so they do not appear in reprs or logs.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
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
    chart_rules: str = "lebanese"
    """Chart-of-accounts rules file, ``<taxonomy_dir>/charts/<chart_rules>.yaml``."""
    private_data_dir: Path = Path("data/private")
    synthetic_dir: Path = Path("data/synthetic")
    """Fabricated trial balances with ground truth (committed; never client data)."""
    llm_api_key: SecretStr | None = None

    # Triage and release thresholds. All three are assumptions until the firm
    # confirms them (docs/roadmap.md, open domain questions).
    auto_pass_confidence: float = Field(default=0.90, ge=0.0, le=1.0)
    """A mapping below this confidence always goes to the accountant."""
    material_share: Decimal = Field(default=Decimal("0.05"), gt=0, le=1)
    """A balance at or above this share of total debits always goes to the accountant."""
    yoy_change_threshold: Decimal = Field(default=Decimal("0.25"), gt=0)
    """A line moving more than this share vs prior year needs acknowledgement."""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once."""
    return Settings()
