"""Normalisation for free text that arrives from untrusted TB files.

Account names may be Arabic, French, English or mixed, and may contain
prompt-injection attempts. We never interpret or sanitise *meaning*; we only
make the representation canonical (Unicode NFC, trimmed) and reject control
characters that have no business in a label. Everything else is stored
verbatim as plain data.

Unicode *format* characters (category ``Cf``, e.g. the right-to-left mark
U+200F or the zero-width non-joiner U+200C) are allowed because Arabic text
legitimately contains them. The exception is the bidirectional *override and
isolate* controls (U+202A-U+202E, U+2066-U+2069): they can make text display
differently from what it contains ("Trojan Source"), so they are rejected.
Ingest strips them explicitly, with a note; this is the backstop.
"""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
"""Bidirectional embedding/override (U+202A-U+202E) and isolate (U+2066-U+2069) controls."""


def normalize_label(value: str) -> str:
    """Return ``value`` NFC-normalised and trimmed; reject control and bidi override characters."""
    normalized = unicodedata.normalize("NFC", value).strip()
    if any(unicodedata.category(char) == "Cc" for char in normalized):
        raise ValueError("text must not contain control characters")
    if any(char in BIDI_CONTROLS for char in normalized):
        raise ValueError(
            "text must not contain bidirectional override or isolate characters "
            "(U+202A-U+202E, U+2066-U+2069)"
        )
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
