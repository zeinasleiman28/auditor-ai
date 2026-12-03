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
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    """Level of the ``auditor_ai`` JSON log on stderr (``observability.log``). WARNING by
    default, so a plain run logs nothing; INFO shows one record per batch and the run summary."""
    taxonomy_dir: Path = Path("taxonomies")
    chart_rules: str = "lebanese"
    """Chart-of-accounts rules file, ``<taxonomy_dir>/charts/<chart_rules>.yaml``."""
    private_data_dir: Path = Path("data/private")
    synthetic_dir: Path = Path("data/synthetic")
    """Fabricated trial balances with ground truth (committed; never client data)."""
    llm_api_key: SecretStr | None = None
    ai_review_model: str = "claude-haiku-5-5"
    """Low-cost model used only by the browser's explicitly opted-in AI Review chat."""
    ai_review_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    ai_review_max_output_tokens: int = Field(default=1200, ge=256, le=4096)

    # The LLM mapping agent (roadmap step 6). Client data never goes to a cloud
    # model until the privacy design allows it (principle 8): the switch below
    # is off by default and the cloud adapter refuses to start without it.
    cloud_llm_enabled: bool = False
    """Allow the Anthropic adapter to run. Off: only fake clients in tests and evals."""
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)
    """Retries the SDK makes on 429 and 5xx; the agent adds none of its own."""
    llm_max_output_tokens: int = Field(default=8000, ge=256)
    llm_batch_size: int = Field(default=40, ge=1, le=200)
    """Accounts per request. A failed request costs its batch, nothing more."""

    # Which model backend the agent uses (ADR 0006). The local model is the
    # production path: the firm cannot send client data to a cloud API. These
    # settings are not secrets and may come from .env; the API key stays as above.
    llm_backend: Literal["none", "local", "anthropic"] = "none"
    """``none`` (default) refuses to run the agent; ``local`` is an OpenAI-compatible
    or Ollama server on this machine or the firm's LAN; ``anthropic`` is the cloud
    adapter, for synthetic data and evals only, and still needs the cloud switch."""
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"
    """The local server. Only loopback and RFC 1918 hosts are accepted (``netguard``)."""
    local_llm_model: str | None = None
    """The model tag to ask for (``ollama list``). No default: fail closed."""
    local_llm_timeout_seconds: float = Field(default=300.0, gt=0)
    """Per request. One request per batch, no retry: a slow model is not billed in time twice."""
    local_llm_api: Literal["openai", "ollama"] = "openai"
    """Wire shape: OpenAI ``/chat/completions`` with ``response_format``, or Ollama's
    native ``/api/chat`` with ``format``. Which one a model honours is a finding per model."""
    eval_machine: str = "unspecified"
    """Free text recorded in eval reports (CPU, RAM, GPU), so latency figures are comparable."""

    # Sign-in (ADR 0009). Off by default: without a Supabase project the app runs as before.
    auth_provider: Literal["none", "supabase"] = "none"
    """``supabase``: Google sign-in through Supabase, audit firms and invitations; ``none``:
    no sign-in. The workbook app refuses to start when ``supabase`` is half configured."""
    supabase_url: str | None = None
    """The project URL, ``https://<ref>.supabase.co``; ``http://`` only on this machine."""
    supabase_anon_key: SecretStr | None = None
    """The project's public anon key. Never the service-role key, which bypasses every rule."""
    auth_session_hours: int = Field(default=8, ge=1, le=24)
    """How long a sign-in lasts before the user signs in again."""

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
