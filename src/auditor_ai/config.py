"""Centralised configuration. Every setting is read here and nowhere else.

Values come from environment variables prefixed ``AUDITOR_AI_`` or from a local
``.env`` file (never committed; see ``.env.example``). Secrets use
``SecretStr`` so they do not appear in reprs or logs.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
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

    # The LLM mapping agent (roadmap step 6). Client data never goes to a cloud
    # model until the privacy design allows it (principle 8): the switch below
    # is off by default and the cloud adapter refuses to start without it.
    cloud_llm_enabled: bool = False
    """Allow the Anthropic adapter to run. Off: only fake clients in tests and evals."""
    assistant_cloud_allowed: bool = False
    """Allow the questions-about-the-figures assistant to use the cloud adapter. The assistant
    reads amounts, which the mapping agent never does, so the cloud switch alone is not enough
    for it. Off by default; for synthetic data only, like every cloud use."""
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
    local_llm_timeout_seconds: float = Field(default=900.0, gt=0)
    """Per request. One request per batch, no retry: a slow model is not billed in time twice.
    900 s: on a CPU the 7B model's slower recorded run took 237 s at the 95th percentile for a
    request of 10 accounts, and the slowest request ever recorded took 462 s
    (``docs/eval-results.md``); the earlier 300 s cut such requests off."""
    local_llm_batch_size: int = Field(default=10, ge=1, le=200)
    """Accounts per request for the local model, used when ``llm_batch_size`` was not set
    (``agent_batch_size``). 10 is the size of every recorded local run; 40 accounts in one
    request take about 500 s on a CPU at the recorded 12.4 s per account."""
    local_llm_api: Literal["openai", "ollama"] = "openai"
    """Wire shape: OpenAI ``/chat/completions`` with ``response_format``, or Ollama's
    native ``/api/chat`` with ``format``. Which one a model honours is a finding per model."""
    eval_machine: str = "unspecified"
    """Free text recorded in eval reports (CPU, RAM, GPU), so latency figures are comparable."""

    # Triage and release thresholds. All three are assumptions until the firm
    # confirms them (docs/roadmap.md, open domain questions).
    auto_pass_confidence: float = Field(default=0.90, ge=0.0, le=1.0)
    """A mapping below this confidence always goes to the accountant."""
    fairly_sure_confidence: float = Field(default=0.70, ge=0.0, le=1.0)
    """PLACEHOLDER, to confirm with the firm. The page shows a score as one of three words:
    "Sure" at or above ``auto_pass_confidence``, "Fairly sure" at or above this, "Unsure"
    below (increment 6). Must not exceed ``auto_pass_confidence``."""
    material_share: Decimal = Field(default=Decimal("0.05"), gt=0, le=1)
    """A balance at or above this share of total debits always goes to the accountant."""
    yoy_change_threshold: Decimal = Field(default=Decimal("0.25"), gt=0)
    """A line moving more than this share vs prior year needs acknowledgement."""

    @property
    def agent_batch_size(self) -> int:
        """Accounts per request for the configured backend: ``llm_batch_size`` when it was set
        (in the environment, in ``.env`` or in code); otherwise ``local_llm_batch_size`` for the
        local model and the general default for every other backend. The evaluation reads
        ``llm_batch_size`` itself, so its recorded numbers do not depend on this choice."""
        if self.llm_backend == "local" and "llm_batch_size" not in self.model_fields_set:
            return self.local_llm_batch_size
        return self.llm_batch_size

    @model_validator(mode="after")
    def _fairly_sure_below_sure(self) -> "Settings":
        if self.fairly_sure_confidence > self.auto_pass_confidence:
            raise ValueError(
                "fairly_sure_confidence must not exceed auto_pass_confidence: the three words "
                "are ordered"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once."""
    return Settings()
