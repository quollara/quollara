"""Try a check on a few example rows, before any real data.

``evaluate`` shows, row by row, whether each example fails, passes, is
skipped, is invalid, or is out of the check's ``where=`` scope: a unit test for a
declaration, in a notebook or in a team's tests. It needs no source and no
engine, and shows the value every runtime must compute; a run's mean may
differ from it within the accuracy ``Mean`` allows.
Differences usually affect the last digits, but cancellation of large
opposite values can lose a small mean. It is meant for a few rows; use
``qa.run`` for data.
"""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from quollara.core import arrow, ir, reference, typecheck
from quollara.core.missing import NAN, Kind, Missing
from quollara.core.planning import CheckKeys, marked_plan, plan_checks
from quollara.core.rule import Outcome, Rule, validate_ir
from quollara.core.words import statement, written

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
            ``"skipped: <column> is missing"``, ``"invalid: <reason>"``, or
            ``"out of scope"``. Empty for a custom rule without a failing-row
            condition.
        failing: The positions of the rows that fail.
        skipped: The positions of the rows skipped because a value the rule
            needs is missing.
        invalid: The positions of the rows that are invalid for the check:
            one of its expressions, or its ``where=``, fails on the row.
        outcome: The rule's decision on the reference values. A run's mean
            can differ within the accuracy Quollara defines for a mean, so a
            tight bound can give a different decision.
    """

    rule: Rule
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    verdicts: tuple[str, ...]
    failing: tuple[int, ...]
    skipped: tuple[int, ...]
    outcome: Outcome
    invalid: tuple[int, ...] = ()

    @property
    def passed(self) -> bool:
        """Whether the rule passes on these rows."""
        return self.outcome.passed

    def __str__(self) -> str:
        """Returns the rule, a table of the rows and verdicts, and the outcome."""
        lines = _aligned(self._table())
        return "\n".join([statement(self.rule), "", *lines, "", self._decision()])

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
            f"<div><p><strong>{html.escape(statement(self.rule))}</strong></p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
            f"<p>{html.escape(self._decision())}</p></div>"
        )

    def _table(self) -> list[list[str]]:
        verdict = ["verdict"] if self.verdicts else []
        table = [["row", *self.columns, *verdict]]
        for position, row in enumerate(self.rows):
            values = [_cell(row[c]) for c in self.columns]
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
    missing: Missing | Sequence[Kind] = (NAN,),
) -> Evaluation:
    """Shows what a rule does with a few example rows, without data or an engine.

    The rule is type-checked as a run checks it, and computed with Quollara's
    own definition of each expression. Each row gets a verdict:

    - ``"out of scope"``: ``where=`` does not select it;
    - ``"invalid: <reason>"``: one of the check's expressions, or its
      ``where=``, fails on the row, such as an ``add`` that overflows; the
      check's other values leave it out;
    - ``"fails"``: the rule's failing-row condition selects it;
    - ``"skipped: <column> is missing"``: judged alone, the row is skipped
      because a value the rule needs is missing;
    - ``"passes"``: none of these.

    A custom rule without a failing-row condition gives no verdicts, only its
    outcome. Means use the exact stored values, rounded once to a float;
    a runtime may differ within ``Mean``'s accuracy.

    Example:
        ```python
        tried = qa.testing.evaluate(
            qa.rules.Satisfies(ir.col("amount").gt(0)),
            [{"amount": 0.0}, {"amount": None}, {"amount": 5.0}],
        )
        print(tried)                  # the rows, with their verdicts
        assert tried.failing == (0,)
        ```

    Args:
        rule: The rule to try.
        rows: Dicts of column names to values, with None for missing, or a
            pyarrow ``Table``. A column a dict leaves out is missing in that
            row.
        schema: Types for some columns of dict rows, such as
            ``{"created_at": pa.date32()}``. Other columns take their values'
            types.
        missing: What counts as missing besides no value, as a suite's
            ``missing=``: ``[qa.NAN]`` by default, as in a suite.

    Returns:
        Each row's verdict, the failing and skipped positions, and the rule's
        outcome on these rows.

    Raises:
        IRTypeError: If the rule cannot run on these columns, with the reason
            a run gives.
        TypeError: If the rule's metrics are not Quollara expressions, its
            ``evaluate`` returns no ``Outcome``, or ``rows`` or ``schema`` has
            the wrong type.
        ValueError: If a column's values don't fit its declared type, or one
            type when it has none, or ``schema`` names a column no row has.
    """
    table = _table(rows, schema)
    validate_ir(rule, rule.metrics(), rule.failing_rows())
    # The rule is planned and type-checked as a run plans and checks it, so
    # its errors, and how it reads numbers, are a run's.
    planned = marked_plan(plan_checks([rule], failing_rows=True), Missing.of(missing))
    checked = typecheck.check_plan(planned, table.schema)
    plan, keys, errors = checked.plan, CheckKeys(0), checked.errors
    if errors:
        # A run's check has the first of its errors, as its reason.
        first = next((key for key in keys.deciding(rule) if key in errors), None)
        raise errors[first] if first is not None else next(iter(errors.values()))
    metrics = {
        name: plan.metrics[keys.metric(name)]
        for name, metric in rule.metrics().items()
        if not isinstance(metric, ir.CountInvalid)
    }
    condition = plan.failing_rows.get(keys.failing_rows)

    every = table.to_pylist()
    in_scope = list(range(len(every)))
    reasons: dict[int, str] = {}
    if (where := plan.scopes.get(keys.applies_to)) is not None:
        in_scope = reference.rows_where(where, every)
        # A row its where= fails on is invalid, not out of scope.
        for position in range(len(every)):
            if (reason := _failure(where, every, position)) is not None:
                reasons[position] = reason
    scoped = [every[i] for i in in_scope]
    if (counted := plan.metrics.get(keys.invalid)) is not None:
        assert isinstance(counted, ir.CountWhere)  # count_where(fails(...))
        for index, position in enumerate(in_scope):
            if (reason := _failure(counted.predicate, scoped, index)) is not None:
                reasons[position] = reason
    # The check's values are computed on its valid rows alone, as a run's.
    valid = [position for position in in_scope if position not in reasons]
    subset = [every[i] for i in valid]
    outcome = _decide(rule, metrics, subset, invalid=len(reasons))
    columns, examples = tuple(table.schema.names), tuple(every)
    invalid = tuple(sorted(reasons))
    if condition is None:
        return Evaluation(rule, columns, examples, (), (), (), outcome, invalid)

    failing = {valid[i] for i in reference.failing_positions(condition, subset, None)}
    scope = set(in_scope) | set(reasons)
    verdicts, skipped = [], []
    for position, row in enumerate(every):
        if position not in scope:
            verdicts.append("out of scope")
        elif position in reasons:
            verdicts.append(f"invalid: {reasons[position]}")
        elif position in failing:
            verdicts.append("fails")
        elif (lacking := _missing(rule, metrics, row, position)) is not None:
            verdicts.append(f"skipped: {_either(lacking)} is missing")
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
        invalid,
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
    # Every row's columns, in the order they first appear; a row without
    # one has a missing value there.
    names = list(dict.fromkeys(name for row in rows for name in row))
    unknown = [column for column in declared if column not in names]
    if unknown:
        listed = ", ".join(repr(column) for column in unknown)
        raise ValueError(f"schema names {listed}, which no row has")
    columns = {}
    for name in names:
        values = [row.get(name) for row in rows]
        # A declared type is used as it is; only the other columns take
        # their values' types.
        try:
            columns[name] = pa.array(values, type=declared.get(name))
        except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as exc:
            if name in declared:
                problem = f"don't fit {declared[name]}: {exc}"
            else:
                problem = f"don't fit one type ({exc}); declare it with schema="
            raise ValueError(f"the values of {name!r} {problem}") from exc
    return pa.table(columns) if columns else arrow.without_columns(len(rows))


def _failure(node: ir.Expr, rows: list[reference.Row], index: int) -> str | None:
    """Why ``node`` fails on ``rows[index]``, in Quollara's words; None if not."""
    operands = node.operands if isinstance(node, ir.Fails) else (node,)
    for operand in operands:
        try:
            reference.evaluate(operand, rows, index)
        except reference.RowFailure as exc:
            return str(exc)
    return None


def _decide(
    rule: Rule,
    metrics: Mapping[str, ir.Agg],
    rows: list[reference.Row],
    *,
    invalid: int = 0,
) -> Outcome:
    """Decides the rule on the reference values of some valid rows."""
    values = {
        name: reference.aggregate(metrics[name], rows) if name in metrics else invalid
        for name in rule.metrics()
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


def _cell(value: Any) -> str:
    r"""Returns a row's value as the table shows it, always on one line.

    Text is shown as Python writes it, so a line break or a tab inside a
    value reads as ``\n`` or ``\t`` and keeps the value in its row.
    """
    if value is None:
        return _MISSING
    return repr(value) if isinstance(value, str) else written(value)


def _aligned(table: list[list[str]]) -> list[str]:
    """Pads each column to its widest cell; lines carry no trailing spaces."""
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    return [
        "  ".join(
            cell.ljust(width) for cell, width in zip(row, widths, strict=True)
        ).rstrip()
        for row in table
    ]
