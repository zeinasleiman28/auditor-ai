"""One place turns ``Settings.llm_backend`` into an ``LLMClient`` (ADR 0006).

The default, ``none``, refuses to run the agent at all: nobody reaches a model
by accident. ``local`` is the production path. ``anthropic`` is for synthetic
data and evals only and still needs the cloud switch; its adapter is imported
inside that branch, so importing this module never loads the SDK.
"""

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.llm import LLMClient, LLMError, LLMErrorKind
from auditor_ai.mapping.local_client import LocalClient


def make_llm_client(settings: Settings | None = None) -> LLMClient:
    """The client the settings ask for, or ``LLMError`` saying why there is none."""
    s = settings or get_settings()
    if s.llm_backend == "local":
        return LocalClient.from_settings(s)
    if s.llm_backend == "anthropic":
        # Loading the SDK costs seconds; only this branch pays it.
        from auditor_ai.mapping.anthropic_client import AnthropicClient  # noqa: PLC0415

        return AnthropicClient.from_settings(s)
    raise LLMError(
        LLMErrorKind.DISABLED,
        "no model backend selected; set AUDITOR_AI_LLM_BACKEND=local (or anthropic for "
        "synthetic data only)",
    )
