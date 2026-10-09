"""Taxonomy contracts: a reporting framework as validated, immutable data.

A taxonomy lists statements, and each statement lists lines in presentation
order. A line is either a **leaf** (it has a ``sign``, its normal balance) or a
**subtotal** (it has ``subtotal_of``, the lines it adds up), never both.

Mixed-sign figures (gross profit, operating profit, profit) cannot be
subtotals. A statement declares them as **computed figures**: lines and other
figures to add, and lines and other figures to subtract. The statement builder
evaluates them deterministically. ``profit_to_equity`` names the profit figure
that is carried into equity, because the trial balance is pre-closing.

Structural rules are checked once, at construction, in this order:

1. statement ids are unique; line and figure ids are unique across the taxonomy;
2. every ``subtotal_of`` reference names a line in the same statement;
3. subtotals contain no cycles;
4. all lines under a subtotal share one sign;
5. every computed-figure reference names a line or figure in the same statement;
6. computed figures contain no cycles;
7. the profit carried to equity is a computed figure that counts every leaf of
   its statement exactly once: credit leaves added, debit leaves subtracted.
   The equity it joins is a credit line.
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


class ComputedFigure(BaseModel):
    """A mixed-sign figure: the sum of ``add`` minus the sum of ``subtract``.

    Each reference is a line or another computed figure, taken at its
    presented amount (positive in the line's normal direction).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: LineId
    title: Label
    add: tuple[LineId, ...] = ()
    subtract: tuple[LineId, ...] = ()

    @model_validator(mode="after")
    def _check_terms(self) -> Self:
        terms = [*self.add, *self.subtract]
        if not terms:
            raise ValueError(f"computed figure {self.id!r} has nothing to add or subtract")
        repeated = sorted({ref for ref in terms if terms.count(ref) > 1})
        if repeated:
            raise ValueError(
                f"computed figure {self.id!r} lists {', '.join(repeated)} more than once"
            )
        return self


class Statement(BaseModel):
    """One statement (e.g. financial position): its lines in presentation order,
    and the computed figures derived from them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Identifier
    title: Label
    lines: tuple[Line, ...] = Field(min_length=1)
    computed: tuple[ComputedFigure, ...] = ()


class ProfitToEquity(BaseModel):
    """Which computed profit is added to which equity line (pre-closing TB)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profit: LineId
    equity: LineId


class Taxonomy(BaseModel):
    """A complete, structurally valid reporting framework."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    framework: Identifier
    version: Label
    status: TaxonomyStatus
    statements: tuple[Statement, ...] = Field(min_length=1)
    profit_to_equity: ProfitToEquity | None = None

    def lines_by_id(self) -> dict[str, Line]:
        """Every line in the taxonomy, keyed by id."""
        return {line.id: line for statement in self.statements for line in statement.lines}

    def computed_by_id(self) -> dict[str, ComputedFigure]:
        """Every computed figure in the taxonomy, keyed by id."""
        return {fig.id: fig for statement in self.statements for fig in statement.computed}

    def expand(self, item_id: str) -> dict[str, int]:
        """Express a line or computed figure as leaf lines with coefficients.

        The result maps each leaf id to how many times its *presented* amount
        counts (+1 added, -1 subtracted). Leaves that cancel out are omitted.
        """
        lines, figures = self.lines_by_id(), self.computed_by_id()
        totals: dict[str, int] = {}

        def walk(ref: str, factor: int) -> None:
            if ref in figures:
                for term in figures[ref].add:
                    walk(term, factor)
                for term in figures[ref].subtract:
                    walk(term, -factor)
                return
            line = lines[ref]
            if line.subtotal_of is None:
                totals[ref] = totals.get(ref, 0) + factor
                return
            for child in line.subtotal_of:
                walk(child, factor)

        walk(item_id, 1)
        return {leaf: n for leaf, n in totals.items() if n != 0}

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
        _check_computed_references(self)
        _check_no_computed_cycles(self)
        _check_profit_to_equity(self)
        return self


def _item_ids(statement: Statement) -> list[str]:
    """Ids of a statement's lines and computed figures, which share one namespace."""
    return [line.id for line in statement.lines] + [fig.id for fig in statement.computed]


def _duplicates(ids: list[str]) -> list[str]:
    return sorted({item for item in ids if ids.count(item) > 1})


def _check_unique_ids(taxonomy: Taxonomy) -> None:
    statement_dupes = _duplicates([s.id for s in taxonomy.statements])
    if statement_dupes:
        raise ValueError(f"duplicate statement id: {', '.join(statement_dupes)}")
    line_dupes = _duplicates([line.id for s in taxonomy.statements for line in s.lines])
    if line_dupes:
        raise ValueError(f"duplicate line id: {', '.join(line_dupes)}")
    item_dupes = _duplicates([item_id for s in taxonomy.statements for item_id in _item_ids(s)])
    if item_dupes:
        raise ValueError(f"computed figure id already used: {', '.join(item_dupes)}")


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


def _check_computed_references(taxonomy: Taxonomy) -> None:
    statement_of = {item_id: s.id for s in taxonomy.statements for item_id in _item_ids(s)}
    for statement in taxonomy.statements:
        for figure in statement.computed:
            for ref in (*figure.add, *figure.subtract):
                if ref not in statement_of:
                    raise ValueError(
                        f"computed figure {figure.id!r} references unknown line or figure {ref!r}"
                    )
                if statement_of[ref] != statement.id:
                    raise ValueError(
                        f"computed figure {figure.id!r} in statement {statement.id!r} "
                        f"references {ref!r} in statement {statement_of[ref]!r}; computed "
                        "figures must stay within one statement"
                    )


def _check_no_computed_cycles(taxonomy: Taxonomy) -> None:
    figures = taxonomy.computed_by_id()
    done: set[str] = set()

    def visit(figure_id: str, path: list[str]) -> None:
        if figure_id in path:
            cycle = [*path[path.index(figure_id) :], figure_id]
            raise ValueError(f"computed figure cycle: {' -> '.join(cycle)}")
        if figure_id in done:
            return
        figure = figures[figure_id]
        for ref in (*figure.add, *figure.subtract):
            if ref in figures:
                visit(ref, [*path, figure_id])
        done.add(figure_id)

    for figure_id in figures:
        visit(figure_id, [])


def _check_profit_to_equity(taxonomy: Taxonomy) -> None:
    link = taxonomy.profit_to_equity
    if link is None:
        return
    if link.profit not in taxonomy.computed_by_id():
        raise ValueError(f"profit_to_equity.profit {link.profit!r} must be a computed figure")
    if link.equity not in taxonomy.lines_by_id():
        raise ValueError(f"profit_to_equity.equity {link.equity!r} must be a line")
    if taxonomy.sign_of(link.equity) is not Sign.CREDIT:
        raise ValueError(f"profit_to_equity.equity {link.equity!r} must be a credit line")

    statement = next(s for s in taxonomy.statements if link.profit in {f.id for f in s.computed})
    expanded = taxonomy.expand(link.profit)
    problems = []
    for line in statement.lines:
        if line.sign is None:
            continue
        expected = 1 if line.sign is Sign.CREDIT else -1
        actual = expanded.get(line.id, 0)
        if actual != expected:
            problems.append(f"{line.id} counted {actual:+d}, expected {expected:+d}")
    if problems:
        raise ValueError(
            f"profit figure {link.profit!r} must add every credit leaf and subtract every "
            f"debit leaf of statement {statement.id!r} exactly once: {'; '.join(problems)}"
        )
