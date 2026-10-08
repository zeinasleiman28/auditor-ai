"""Taxonomy contracts: a reporting framework as validated, immutable data.

A taxonomy lists statements, and each statement lists lines in presentation
order. A line is either a **leaf** (it has a ``sign``, its normal balance) or a
**subtotal** (it has ``subtotal_of``, the lines it adds up), never both.

Structural rules are checked once, at construction, in this order:

1. statement ids are unique, and line ids are unique across the taxonomy;
2. every ``subtotal_of`` reference names a line in the same statement;
3. subtotals contain no cycles;
4. all lines under a subtotal share one sign. Mixed-sign figures such as
   profit are computed by the statement builder, not declared here.
"""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from auditor_ai.domain.mapping import LineId
from auditor_ai.domain.text import Label

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
"""A framework or statement identifier, e.g. ``ifrs_full`` or ``sofp``."""


class Sign(StrEnum):
    """The normal balance of a leaf line."""

    DEBIT = "debit"  # presented as debits - credits
    CREDIT = "credit"  # presented as credits - debits


class TaxonomyStatus(StrEnum):
    """Review state of a taxonomy file. Only an accountant moves it to REVIEWED."""

    PLACEHOLDER = "PLACEHOLDER"
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"


class Line(BaseModel):
    """One statement line: a leaf with a sign, or a subtotal of other lines."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: LineId
    title: Label
    sign: Sign | None = None
    subtotal_of: tuple[LineId, ...] | None = None

    @model_validator(mode="after")
    def _check_kind(self) -> Self:
        if self.sign is not None and self.subtotal_of is not None:
            raise ValueError(
                f"line {self.id!r} has both 'sign' and 'subtotal_of'; "
                "a leaf has a sign, a subtotal has subtotal_of"
            )
        if self.sign is None and self.subtotal_of is None:
            raise ValueError(f"line {self.id!r} has neither 'sign' nor 'subtotal_of'")
        if self.subtotal_of is not None:
            if not self.subtotal_of:
                raise ValueError(f"subtotal {self.id!r} has an empty 'subtotal_of'")
            repeated = sorted({ref for ref in self.subtotal_of if self.subtotal_of.count(ref) > 1})
            if repeated:
                raise ValueError(f"subtotal {self.id!r} lists {', '.join(repeated)} more than once")
        return self


class Statement(BaseModel):
    """One statement (e.g. financial position) and its lines in presentation order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Identifier
    title: Label
    lines: tuple[Line, ...] = Field(min_length=1)


class Taxonomy(BaseModel):
    """A complete, structurally valid reporting framework."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    framework: Identifier
    version: Label
    status: TaxonomyStatus
    statements: tuple[Statement, ...] = Field(min_length=1)

    def lines_by_id(self) -> dict[str, Line]:
        """Every line in the taxonomy, keyed by id."""
        return {line.id: line for statement in self.statements for line in statement.lines}

    def sign_of(self, line_id: str) -> Sign:
        """The sign of a leaf, or the common sign of the leaves under a subtotal."""
        line = self.lines_by_id()[line_id]
        if line.sign is not None:
            return line.sign
        # A line without a sign is a non-empty subtotal (Line._check_kind), and
        # its leaves share one sign (_check_uniform_signs), so any child will do.
        children = line.subtotal_of or ()
        return self.sign_of(children[0])

    @model_validator(mode="after")
    def _check_structure(self) -> Self:
        _check_unique_ids(self)
        _check_references(self)
        _check_no_cycles(self)
        _check_uniform_signs(self)
        return self


def _duplicates(ids: list[str]) -> list[str]:
    return sorted({item for item in ids if ids.count(item) > 1})


def _check_unique_ids(taxonomy: Taxonomy) -> None:
    statement_dupes = _duplicates([s.id for s in taxonomy.statements])
    if statement_dupes:
        raise ValueError(f"duplicate statement id: {', '.join(statement_dupes)}")
    line_dupes = _duplicates([line.id for s in taxonomy.statements for line in s.lines])
    if line_dupes:
        raise ValueError(f"duplicate line id: {', '.join(line_dupes)}")


def _check_references(taxonomy: Taxonomy) -> None:
    statement_of = {line.id: s.id for s in taxonomy.statements for line in s.lines}
    for statement in taxonomy.statements:
        for line in statement.lines:
            for ref in line.subtotal_of or ():
                if ref not in statement_of:
                    raise ValueError(f"subtotal {line.id!r} references unknown line {ref!r}")
                if statement_of[ref] != statement.id:
                    raise ValueError(
                        f"subtotal {line.id!r} in statement {statement.id!r} references "
                        f"{ref!r} in statement {statement_of[ref]!r}; subtotals must stay "
                        "within one statement"
                    )


def _check_no_cycles(taxonomy: Taxonomy) -> None:
    children = {line_id: line.subtotal_of or () for line_id, line in taxonomy.lines_by_id().items()}
    done: set[str] = set()

    def visit(line_id: str, path: list[str]) -> None:
        if line_id in path:
            cycle = [*path[path.index(line_id) :], line_id]
            raise ValueError(f"subtotal cycle: {' -> '.join(cycle)}")
        if line_id in done:
            return
        for child in children[line_id]:
            visit(child, [*path, line_id])
        done.add(line_id)

    for line_id in children:
        visit(line_id, [])


def _check_uniform_signs(taxonomy: Taxonomy) -> None:
    lines = taxonomy.lines_by_id()

    def leaf_signs(line_id: str) -> set[Sign]:
        line = lines[line_id]
        if line.sign is not None:
            return {line.sign}
        signs: set[Sign] = set()
        for child in line.subtotal_of or ():
            signs |= leaf_signs(child)
        return signs

    for line_id, line in lines.items():
        if line.subtotal_of is not None and len(leaf_signs(line_id)) > 1:
            raise ValueError(
                f"subtotal {line_id!r} mixes debit and credit lines; mixed-sign figures "
                "such as profit are computed by the statement builder"
            )
