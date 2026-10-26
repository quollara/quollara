"""Native Trino execution compared with the independent portable definition."""

import math
from collections.abc import Callable, Sequence
from typing import Any, cast

import pyarrow as pa
import pytest
from hypothesis import given
from support.native import ROWS, expressions
from support.trino import native_table
from support.trino import trino_connect as trino_connect

from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Execution, Plan
from quollara.runtimes.trino import TrinoRuntime

from .means import EXTREME_MEANS
from .strategies import mean_tables
from .values import same, within_mean_accuracy

pytestmark = [pytest.mark.trino, pytest.mark.integration]


def _predicates(expressions: Sequence[ir.Expr]) -> list[ir.Agg]:
    # Checking all three outcomes distinguishes false from unknown, which
    # matters for both skipped rows and evidence membership.
    return [
        ir.count_where(outcome)
        for expression in expressions
        for outcome in (expression, ~expression, expression.is_null())
    ]


def _assert_metrics(
    execution: Execution,
    nodes: Sequence[ir.Agg],
    rows: list[dict[str, Any]],
    scope: ir.Expr | None = None,
) -> None:
    for start in range(0, len(nodes), 12):
        metrics = {str(i): node for i, node in enumerate(nodes[start : start + 12])}
        plan = Plan(
            metrics, scopes={} if scope is None else dict.fromkeys(metrics, scope)
        )
        checked = typecheck.check_plan(plan, execution.schema)
        result = checked.completed(execution.compute(checked.plan))
        assert result.errors == {}, result.errors
        for key, node in metrics.items():
            resolved = typecheck.resolve(node, execution.schema)
            if isinstance(resolved, ir.Mean):
                values = [
                    reference.evaluate(resolved.operand, rows, i)
                    for i in range(len(rows))
                ]
                assert within_mean_accuracy(result.values[key], values), str(node)
            else:
                assert same(result.values[key], reference.aggregate(resolved, rows)), (
                    str(node),
                    result.values[key],
                )


class TestTrinoNativeExpressions:
    @pytest.mark.parametrize("empty", [False, True])
    def test_values_scopes_and_empty_identities_match_reference(
        self, trino_connect: Callable[[], Any], empty: bool
    ) -> None:
        rows = [] if empty else ROWS
        declaration = (
            "sku varchar, status varchar, active boolean, n bigint, other bigint, "
            "f double, g double, amount decimal(10,2), dates varchar, created date, "
            'ts timestamp(6) with time zone, "local" timestamp(6), clock time(6)'
        )
        nodes = _predicates(expressions())
        for column in ROWS[0]:
            nodes.extend(
                agg(ir.col(column))
                for agg in (ir.count, ir.n_unique, ir.minimum, ir.maximum)
            )
        nodes.extend(ir.mean(ir.col(name)) for name in ("n", "f", "g", "amount"))
        with (
            native_table(
                trino_connect, declaration, [tuple(row.values()) for row in rows]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(execution, nodes, rows)
            _assert_metrics(
                execution,
                nodes,
                [r for r in rows if r["status"] == "paid"],
                ir.col("status").eq("paid"),
            )

    def test_nested_navigation_and_quantifiers_match_reference(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        rows: list[dict[str, Any]] = [
            {"n": 2, "a": [1, None, 3], "b": [[1], [], None], "s": {"x.y": "😀é"}},
            {"n": None, "a": [], "b": [], "s": None},
            {"n": 0, "a": None, "b": None, "s": {"x.y": None}},
            {"n": -1, "a": [-1, 0], "b": [[1, None], [2]], "s": {"x.y": ""}},
        ]
        native = [
            (r["n"], r["a"], r["b"], None if r["s"] is None else (r["s"]["x.y"],))
            for r in rows
        ]
        c = ir.col
        exprs = [
            c("a").list_len().eq(0),
            c("s").field("x.y").str_len().eq(3),
            c("a").list_all(lambda e: e.gt(0)),
            c("a").list_any(lambda e: e.gt(0)),
            c("a").list_any(lambda e: e.eq(c("n"))),
            c("b").list_all(
                lambda outer: outer.list_any(lambda inner: inner.gt(c("n")))
            ),
            c("b").list_any(
                lambda outer: outer.list_all(lambda inner: inner.eq(outer.list_len()))
            ),
        ]
        exprs.extend(
            c("a").list_get(i).is_null() for i in (-(2**63), -3, -1, 0, 3, 2**63 - 1)
        )
        with (
            native_table(
                trino_connect,
                "n bigint, a array(bigint), b array(array(bigint)), "
                's row("x.y" varchar)',
                native,
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(execution, _predicates(exprs), rows)

    def test_float32_widens_before_comparison(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        table = pa.table(
            {"f": pa.array([0.1, None, math.nan, math.inf, -math.inf], pa.float32())}
        )
        c = ir.col("f")
        nodes = _predicates(
            [
                c.eq(0.1),
                c.ne(0.1),
                c.is_in([0.1]),
                c.near(0.1, within=0),
                c.between(0.1, 0.1),
            ]
        )
        nodes.extend([ir.minimum(c), ir.maximum(c)])
        with (
            native_table(
                trino_connect, "f real", [(r["f"],) for r in table.to_pylist()]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(execution, nodes, table.to_pylist())

    @pytest.mark.parametrize("values", [[math.nan, None], [0.1, 0.2]])
    def test_float32_extrema_preserve_widened_values_and_nan_order(
        self, trino_connect: Callable[[], Any], values: list[float | None]
    ) -> None:
        table = pa.table({"f": pa.array(values, pa.float32())})
        with (
            native_table(
                trino_connect, "f real", [(r["f"],) for r in table.to_pylist()]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(
                execution,
                [ir.minimum(ir.col("f")), ir.maximum(ir.col("f"))],
                table.to_pylist(),
            )

    def test_regex_and_calendar_semantics(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        strings = [
            None,
            "",
            "A",
            "A\n",
            "A\r",
            "A\r\n",
            "é",
            "😀",
            "a\v",
            "$",
            "]",
            "2024-02-29",
            "2023-02-29",
            "0000-01-01",
            "0001-01-01",
            "9999-12-31",
            "2024-1-01",
            "2024-01-01\n",
            "a\x85",
            "a\u2028",
            "a\u2029",
        ]
        patterns = [
            r"^A$",
            r"(?m)^A$",
            r"(?m)^(?-m:A$)",
            r"(?m:A$)|^$",
            r"(?m)^$",
            r"(?s:.)",
            r"(?s)^A.$",
            r"^.$",
            r"\U0001f600",
            r"(?P<group_name>A)",
            r"\v",
            r"[$]",
            r"[]]",
            r"\$",
            r"^..$",
        ]
        rows = [{"s": s} for s in strings]
        nodes = _predicates([ir.col("s").matches(p) for p in patterns])
        nodes.extend(
            [
                ir.count_where(ir.col("s").is_valid_date()),
                ir.maximum(ir.col("s").str_len()),
            ]
        )
        with (
            native_table(
                trino_connect, "s varchar", [(s,) for s in strings]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(execution, nodes, rows)

    def test_extreme_finite_and_special_means(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        cases = [cast(list[float | None], p.values[0]) for p in EXTREME_MEANS]
        length = max(map(len, cases))
        rows = [
            {
                f"x{i}": values[n] if n < len(values) else None
                for i, values in enumerate(cases)
            }
            for n in range(length)
        ]
        with (
            native_table(
                trino_connect,
                ", ".join(f"x{i} double" for i in range(len(cases))),
                [tuple(r.values()) for r in rows],
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(
                execution, [ir.mean(ir.col(f"x{i}")) for i in range(len(cases))], rows
            )


class TestTrinoGeneratedMeans:
    @given(table=mean_tables())
    def test_accuracy_across_numeric_storage_ranges(
        self, trino_connect: Callable[[], Any], table: pa.Table
    ) -> None:
        dtype = table.schema.field("x").type
        if pa.types.is_decimal(dtype):
            kind = f"decimal({dtype.precision},{dtype.scale})"
        elif pa.types.is_integer(dtype):
            kind = "bigint"
        else:
            kind = "real" if dtype == pa.float32() else "double"
        rows = table.to_pylist()
        with (
            native_table(
                trino_connect, "x " + kind, [(r["x"],) for r in rows]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            _assert_metrics(execution, [ir.mean(ir.col("x"))], rows)
