"""Load taxonomy YAML files into validated ``Taxonomy`` objects.

YAML is parsed with a ``SafeLoader`` subclass, so only plain data types are
ever constructed. The subclass adds one rule: a repeated key in any mapping is
an error. Plain ``yaml.safe_load`` silently keeps the last value, so a line
with two ``sign:`` keys would load with whichever came last.
"""

import re
from collections.abc import Hashable
from pathlib import Path

import yaml
from pydantic import ValidationError
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

from auditor_ai.config import Settings, get_settings
from auditor_ai.taxonomy.models import Taxonomy

_FRAMEWORK_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class TaxonomyError(ValueError):
    """A taxonomy file is missing, is not valid YAML, or breaks a structural rule."""


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """``SafeLoader`` that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: _UniqueKeySafeLoader, node: MappingNode
) -> dict[Hashable, object]:
    loader.flatten_mapping(node)
    seen: set[Hashable] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, Hashable):
            continue  # construct_mapping below rejects unhashable keys itself
        if key in seen:
            raise ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        seen.add(key)
    return loader.construct_mapping(node)


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def load_taxonomy(path: Path) -> Taxonomy:
    """Read, parse and validate one taxonomy file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TaxonomyError(f"cannot read taxonomy file {path}: {exc.strerror}") from exc
    try:
        # S506 is a false positive: _UniqueKeySafeLoader subclasses SafeLoader and
        # only adds the duplicate-key check, so only plain data types are constructed.
        data = yaml.load(text, Loader=_UniqueKeySafeLoader)  # noqa: S506
    except yaml.YAMLError as exc:
        raise TaxonomyError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TaxonomyError(f"{path}: top level must be a mapping, got {type(data).__name__}")
    try:
        return Taxonomy.model_validate(data)
    except ValidationError as exc:
        raise TaxonomyError(f"{path}: invalid taxonomy: {exc}") from exc


def load_framework(name: str, settings: Settings | None = None) -> Taxonomy:
    """Load ``<taxonomy_dir>/<name>.yaml``; the directory comes from settings."""
    if not _FRAMEWORK_NAME.match(name):
        raise TaxonomyError(f"invalid framework name {name!r}")
    taxonomy_dir = (settings or get_settings()).taxonomy_dir
    taxonomy = load_taxonomy(taxonomy_dir / f"{name}.yaml")
    if taxonomy.framework != name:
        raise TaxonomyError(
            f"{name}.yaml declares framework {taxonomy.framework!r}; the file name and "
            "the framework field must match"
        )
    return taxonomy
