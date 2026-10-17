"""Taxonomy: reporting frameworks loaded from versioned YAML files.

* Files live in ``get_settings().taxonomy_dir`` (full IFRS first, Lebanese
  format later); ``load_framework(name)`` reads ``<name>.yaml`` from there.
* Structure is validated with Pydantic at load time: unique ids, leaf or
  subtotal, same-statement references, no cycles, uniform-sign subtotals.
* Adding a framework requires a new YAML file only, never a code change.
"""

from auditor_ai.taxonomy.loader import (
    TaxonomyError,
    UniqueKeySafeLoader,
    load_framework,
    load_taxonomy,
)
from auditor_ai.taxonomy.models import Line, Sign, Statement, Taxonomy, TaxonomyStatus

__all__ = [
    "Line",
    "Sign",
    "Statement",
    "Taxonomy",
    "TaxonomyError",
    "TaxonomyStatus",
    "UniqueKeySafeLoader",
    "load_framework",
    "load_taxonomy",
]
