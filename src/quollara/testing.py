"""Try a check on example rows, before any real data.

:func:`evaluate` shows what a rule does with each of a few hand-written
rows: whether the row fails, passes, is skipped because a value it needs is
missing, or is out of the rule's ``where=`` scope. It is a unit test for a
declaration, in a notebook while writing a check, or in a team's tests.

It needs no source and runs no engine. It computes with the reference
evaluator, :mod:`quollara.core.reference`, which defines what a declaration
means, so it shows what every runtime must compute. That is row by row in
Python, about 30 µs per row for a simple rule: for a few example rows, not
for data. Use ``qa.run`` for data.
"""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from quollara.core import ir, reference, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.rule import Outcome, Rule, validate_ir
from quollara.core.words import definition, written

__all__ = ["Evaluation", "evaluate"]

_MISSING = "—"


@dataclass(frozen=True, eq=False)
class Evaluation:
    """What a rule does with example rows: a verdict per row, and its outcome.

    Prints as a table of the rows with their verdicts, and shows as the same
    table in a notebook.

    Attributes:
        rule: The rule that was tried.
        columns: The rows' columns, in order.
        rows: The rows, with their values as the rule saw them, after any
            ``schema=`` types; None is a missing value.
        verdicts: One per row: ``"fails"``, ``"passes"``,
            ``"skipped: <column> is missing"``, or ``"out of scope"``. Empty
            for a custom rule without a failing-row condition.
        failing: The positions of the rows that fail.
        skipped: The positions of the rows skipped because a value the rule
            needs is missing.
        outcome: The rule's decision, as a run on these rows would make it.
    """

    rule: Rule
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    verdicts: tuple[str, ...]
    failing: tuple[int, ...]
    skipped: tuple[int, ...]
    outcome: Outcome

    @property
    def passed(self) -> bool:
        """Whether the rule passes on these rows."""
        return self.outcome.passed

    def __str__(self) -> str:
        """Returns the rule, a table of the rows and verdicts, and the outcome."""
        lines = _aligned(self._table())
        return "\n".join([definition(self.rule), "", *lines, "", self._decision()])

    def __repr__(self) -> str:
        """Returns the same table as ``str()``, for the interactive prompt."""
        return str(self)

    def _repr_html_(self) -> str:
        """Returns the table as HTML, for notebooks."""
        header, *body = self._table()
        head = "".join(f"<th>{html.escape(cell)}</th>" for cell in header)
        rows = "".join(
            "<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in row) + "</tr>"
            for row in body
        )
        return (
            f"<div><p><strong>{html.escape(definition(self.rule))}</strong></p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
            f"<p>{html.escape(self._decision())}</p></div>"
        )

    def _table(self) -> list[list[str]]:
        verdict = ["verdict"] if self.verdicts else []
        table = [["row", *self.columns, *verdict]]
        for position, row in enumerate(self.rows):
            values = [
                _MISSING if row[c] is None else written(row[c]) for c in self.columns
            ]
            judged = [self.verdicts[position]] if self.verdicts else []
            table.append([str(position), *values, *judged])
        return table

    def _decision(self) -> str:
        verdict = "passes" if self.passed else "fails"
        message = self.outcome.message
        return f"The check {verdict} on these rows" + (
            f": {message}" if message else ""
        )


def evaluate(
    rule: Rule,
    rows: Sequence[Mapping[str, Any]] | pa.Table,
    *,
    schema: Mapping[str, pa.DataType] | None = None,
) -> Evaluation:
    """Shows what a rule does with each of a few example rows.

    Each row gets a verdict:

    - **out of scope:** the row does not definitely match ``where=``;
    - **fails:** the rule's failing-row condition selects it, among the rows
      in scope, so a duplicate fails with the row it repeats;
    - **skipped:** the rule, given that row alone, skips it because a value
      it needs is missing, and the verdict names the column;
    - **passes:** none of these.

    A custom rule with no failing-row condition gives its rows no verdicts;
    the outcome says what it decided. A custom rule that does not report
    skipped rows shows "passes" for them.

    Example::

        paid = ir.col("status").eq("paid")
        tried = qa.testing.evaluate(
            qa.rules.Satisfies(ir.col("amount").gt(0), where=paid),
            [
                {"status": "paid", "amount": 0.0},
                {"status": "paid", "amount": None},
                {"status": None, "amount": None},
            ],
        )
        print(tried)  # fails; skipped: amount is missing; out of scope
        assert tried.failing == (0,)

    Args:
        rule: The rule to try.
        rows: The example rows: dicts of column names to values, with None
            for a missing value, or a pyarrow ``Table``. Dicts are typed as
            ``qa.sources.InMemory`` types them, so a column whose values are
            all None has no type.
        schema: The types of some columns, for rows given as dicts, as
            pyarrow types: ``{"created_at": pa.date32()}``. Other columns
            keep the types their values give.

    Returns:
        The verdicts, the failing and skipped positions, and the outcome.

    Raises:
        TypeError: If the rule hands no IR, ``rows`` is not a list of dicts
            or a ``Table``, a ``schema`` value is not a pyarrow type, or
            ``schema=`` is given with a ``Table``.
        ValueError: If the rows don't fit their types, or ``schema`` names a
            column no row has.
        IRTypeError: If the rule cannot run on these columns, with the
            message a run gives, such as ``ge cannot compare col('amount')
            (string) with 0.01 (floating)``.
    """
    table = _table(rows, schema)
    metrics, condition = rule.metrics(), rule.failing_rows()
    validate_ir(rule, metrics, condition)
    _type_check(rule, metrics, condition, table.schema)
    metrics = {
        name: typecheck.resolve(metric, table.schema)
        for name, metric in metrics.items()
    }
    if condition is not None:
        condition = typecheck.resolve(condition, table.schema)

    every = table.to_pylist()
    in_scope = list(range(len(every)))
    if rule.where is not None:
        resolved_scope = typecheck.resolve(rule.where, table.schema)
        in_scope = reference.rows_where(resolved_scope, every)
    subset = [every[i] for i in in_scope]
    outcome = _decide(rule, metrics, subset)
    columns, examples = tuple(table.schema.names), tuple(every)
    if condition is None:
        return Evaluation(rule, columns, examples, (), (), (), outcome)

    failing = {
        in_scope[i] for i in reference.failing_positions(condition, subset, None)
    }
    scope = set(in_scope)
    verdicts, skipped = [], []
    for position, row in enumerate(every):
        if position not in scope:
            verdicts.append("out of scope")
        elif position in failing:
            verdicts.append("fails")
        elif (missing := _missing(rule, metrics, row, position)) is not None:
            verdicts.append(f"skipped: {_either(missing)} is missing")
            skipped.append(position)
        else:
            verdicts.append("passes")
    return Evaluation(
        rule,
        columns,
        examples,
        tuple(verdicts),
        tuple(sorted(failing)),
        tuple(skipped),
        outcome,
    )


def _table(
    rows: Sequence[Mapping[str, Any]] | pa.Table,
    schema: Mapping[str, pa.DataType] | None,
) -> pa.Table:
    """Converts the example rows to a table, with any declared types."""
    if isinstance(rows, pa.Table):
        if schema is not None:
            raise TypeError(
                "schema= types rows given as dicts; a pyarrow Table has its own types"
            )
        return rows
    if isinstance(rows, Mapping | str) or not isinstance(rows, Sequence):
        raise TypeError(
            f"rows must be a list of dicts, one per row, or a pyarrow Table, "
            f"not a {type(rows).__name__}"
        )
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise TypeError(
                f"rows[{index}] is a {type(row).__name__}, not a dict of column "
                "names to values"
            )
    declared = dict(schema or {})
    for column, data_type in declared.items():
        if not isinstance(data_type, pa.DataType):
            raise TypeError(
                f"schema[{column!r}] is a {type(data_type).__name__}, not a pyarrow "
                "type such as pa.int64()"
            )
    dicts = [dict(row) for row in rows]
    try:
        inferred = pa.Table.from_pylist(dicts)
        unknown = [column for column in declared if column not in inferred.schema.names]
        if unknown:
            names = ", ".join(repr(column) for column in unknown)
            raise ValueError(f"schema names {names}, which no row has")
        if not declared:
            return inferred
        fields = [
            pa.field(f.name, declared.get(f.name, f.type)) for f in inferred.schema
        ]
        return pa.Table.from_pylist(dicts, schema=pa.schema(fields))
    except (pa.ArrowInvalid, pa.ArrowTypeError) as exc:
        raise ValueError(f"the rows don't fit their types: {exc}") from exc


def _type_check(
    rule: Rule,
    metrics: Mapping[str, ir.Agg],
    condition: ir.Expr | None,
    schema: pa.Schema,
) -> None:
    """Raises the error a run would report for the rule, if any."""
    if rule.where is not None:
        typecheck.check_scope(rule.where, schema)  # limits every key, as in a run
    errors = []
    for metric in metrics.values():
        try:
            typecheck.check(metric, schema)
        except IRTypeError as exc:
            errors.append(str(exc))
    if condition is not None:
        try:
            typecheck.check_predicate(condition, schema)
        except IRTypeError as exc:
            errors.append(str(exc))
    if errors:
        # A run joins a check's distinct errors in the same way.
        raise IRTypeError("; ".join(dict.fromkeys(errors)))


def _decide(
    rule: Rule, metrics: Mapping[str, ir.Agg], rows: list[reference.Row]
) -> Outcome:
    """Decides the rule on some rows, as a run on them would."""
    values = {
        name: reference.aggregate(metric, rows) for name, metric in metrics.items()
    }
    outcome = rule.evaluate(values)
    if not isinstance(outcome, Outcome):
        raise TypeError(f"evaluate returned {type(outcome).__name__}, not an Outcome")
    return outcome


def _missing(
    rule: Rule, metrics: Mapping[str, ir.Agg], row: reference.Row, position: int
) -> tuple[str, ...] | None:
    """The columns missing where the rule, given this row alone, skips it."""
    try:
        alone = _decide(rule, metrics, [row])
    except Exception as exc:
        exc.add_note(
            f"while deciding whether row {position} is skipped, by evaluating the "
            "rule on that row alone"
        )
        raise
    return alone.missing_columns if alone.skipped else None


def _either(columns: tuple[str, ...]) -> str:
    # As reports say it: "Latitude or Longitude is missing".
    if len(columns) <= 1:
        return "".join(columns)
    return f"{', '.join(columns[:-1])} or {columns[-1]}"


def _aligned(table: list[list[str]]) -> list[str]:
    """Pads each column to its widest cell; lines carry no trailing spaces."""
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    return [
        "  ".join(
            cell.ljust(width) for cell, width in zip(row, widths, strict=True)
        ).rstrip()
        for row in table
    ]
