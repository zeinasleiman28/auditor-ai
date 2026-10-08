"""Taxonomy: load and validate reporting frameworks from versioned YAML files.

Responsibilities (not yet implemented):

* Load files from ``taxonomies/`` (full IFRS first, Lebanese format later).
* Validate structure with Pydantic: unique line ids, ordering, subtotal
  formulas referencing existing lines, sign conventions.
* Adding a framework must require a new YAML file only, never a code change.
"""
