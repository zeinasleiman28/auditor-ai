"""Normalisation for free text that arrives from untrusted TB files.

Account names may be Arabic, French, English or mixed, and may contain
prompt-injection attempts. We never interpret or sanitise *meaning*; we only
make the representation canonical (Unicode NFC, trimmed) and reject control
characters that have no business in a label. Everything else is stored
verbatim as plain data.

Unicode *format* characters (category ``Cf``, e.g. the right-to-left mark
U+200F) are allowed because Arabic exports legitimately contain them.
"""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints


def normalize_label(value: str) -> str:
    """Return ``value`` NFC-normalised and trimmed; reject control characters."""
    normalized = unicodedata.normalize("NFC", value).strip()
    if any(unicodedata.category(char) == "Cc" for char in normalized):
        raise ValueError("text must not contain control characters")
    return normalized


def _non_empty(value: str) -> str:
    if not value:
        raise ValueError("text must not be empty")
    return value


Label = Annotated[
    str,
    AfterValidator(normalize_label),
    AfterValidator(_non_empty),
    StringConstraints(max_length=512),
]
"""A non-empty, normalised, single-line label such as an account name."""

AccountCode = Annotated[
    str,
    AfterValidator(normalize_label),
    AfterValidator(_non_empty),
    StringConstraints(max_length=64),
]
"""A client-specific account code. Kept as text: codes like ``0401`` keep leading zeros."""

Rationale = Annotated[
    str,
    AfterValidator(normalize_label),
    AfterValidator(_non_empty),
    StringConstraints(max_length=1000),
]
"""A short human- or model-written justification, stored verbatim as data."""
