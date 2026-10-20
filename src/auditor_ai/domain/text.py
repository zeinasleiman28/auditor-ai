"""Normalisation for free text that arrives from untrusted TB files.

Account names may be Arabic, French, English or mixed, and may contain
prompt-injection attempts. We never interpret or sanitise *meaning*; we only
make the representation canonical (Unicode NFC, trimmed) and reject control
characters that have no business in a label. Everything else is stored
verbatim as plain data.

Unicode *format* characters (category ``Cf``) are invisible, so a name that
contains one looks like another name while being different data. Only the five
that Arabic text legitimately uses are allowed: the zero-width non-joiner and
joiner (U+200C, U+200D) and the left-to-right, right-to-left and Arabic letter
marks (U+200E, U+200F, U+061C). Every other format character is rejected; the
bidirectional *override and isolate* controls (U+202A-U+202E, U+2066-U+2069),
which can make text display in a different order ("Trojan Source"), get their
own message. Ingest strips the common invisible characters explicitly, with a
note; this is the backstop.
"""

import unicodedata
from datetime import date
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, StringConstraints

BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
"""Bidirectional embedding/override (U+202A-U+202E) and isolate (U+2066-U+2069) controls."""

ALLOWED_FORMAT_CHARS = frozenset("\u200c\u200d\u200e\u200f\u061c")
"""The format characters Arabic text needs: ZWNJ, ZWJ, LRM, RLM and ALM."""


def char_label(char: str) -> str:
    """``U+200B zero width space``: how an invisible character is named in messages."""
    return f"U+{ord(char):04X} {unicodedata.name(char, 'unnamed').lower()}"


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
    invisible = sorted(
        {
            char
            for char in normalized
            if unicodedata.category(char) == "Cf" and char not in ALLOWED_FORMAT_CHARS
        }
    )
    if invisible:
        listed = ", ".join(char_label(char) for char in invisible)
        raise ValueError(
            f"text must not contain invisible format characters ({listed}); only ZWNJ, ZWJ, "
            "LRM, RLM and ALM are allowed"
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


def quoted(value: Any) -> Any:
    """Accept text only: YAML turns a bare ``701``, ``1.5`` or ``2025-01-01`` into another type.

    Used for every scalar read from a YAML file that must stay text (account codes,
    line ids, dates, amounts). A value YAML has already coerced is rejected with a
    message naming the type it produced, never converted back. The value itself is
    not echoed: the file may hold client data and the message may reach a log.
    """
    if not isinstance(value, str):
        raise ValueError(f"must be a quoted string in the YAML file, got {type(value).__name__}")
    return value


QuotedStr = Annotated[str, BeforeValidator(quoted)]
"""Free text that must be written as a quoted string in YAML."""

QuotedLabel = Annotated[Label, BeforeValidator(quoted)]
"""A ``Label`` that must be written as a quoted string in YAML."""

QuotedAccountCode = Annotated[AccountCode, BeforeValidator(quoted)]
"""An ``AccountCode`` that must be quoted in YAML, so ``0401`` keeps its zero."""

QuotedDate = Annotated[date, BeforeValidator(quoted)]
"""An ISO date written as text (``"2025-12-31"``), parsed after the quote check."""
