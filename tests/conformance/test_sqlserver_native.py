"""Native T-SQL compared with Quollara's independent executable semantics."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

import pytest
from support.sqlserver import native_table
from support.sqlserver import sqlserver_connection_string as sqlserver_connection_string

from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Plan
from quollara.runtimes.sqlserver import SQLServerRuntime

from .values import same, within_mean_accuracy

pytestmark = [pytest.mark.integration, pytest.mark.sqlserver]


class TestSQLServerNativeExpressions:
    def test_mixed_decimal_scales_compare_without_rounding(
        self, sqlserver_connection_string: str
    ) -> None:
        with (
            native_table(
                sqlserver_connection_string,
                "id int, a decimal(38,30), b decimal(38,0)",
                [
                    (1, "0.000000000000000000000000000001", "0"),
                    (2, "0", "0"),
                    (3, "1.000000000000000000000000000001", "1"),
                    (4, "-0.000000000000000000000000000001", "0"),
                ],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            a, b = ir.col("a"), ir.col("b")
            result = execution.compute(
                Plan(
                    {
                        "eq": ir.count_where(a.eq(b)),
                        "ne": ir.count_where(a.ne(b)),
                        "gt": ir.count_where(a.gt(b)),
                        "lt": ir.count_where(a.lt(b)),
                        "max": ir.maximum(a),
                    }
                )
            )
            assert result.errors == {}
            assert result.values == {
                "eq": 1,
                "ne": 3,
                "gt": 2,
                "lt": 1,
                "max": Decimal("1.000000000000000000000000000001"),
            }

    @pytest.mark.parametrize(
        "values",
        [
            [0.0, None, 0.0],
            [None, None],
            [1e308, 1e308],
            [1e308, -1e308, 1.0],
            [5e-324, 5e-324],
        ],
    )
    def test_finite_means_obey_the_portable_accuracy_bound(
        self, sqlserver_connection_string: str, values: list[float | None]
    ) -> None:
        with (
            native_table(
                sqlserver_connection_string, "id int, f float", list(enumerate(values))
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(Plan({"mean": ir.mean(ir.col("f"))}))
            assert result.errors == {}
            assert within_mean_accuracy(result.values["mean"], values)

    def test_real_values_are_widened_before_comparison(
        self, sqlserver_connection_string: str
    ) -> None:
        with (
            native_table(
                sqlserver_connection_string, "id int, f real", [(1, 0.1)]
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(
                Plan(
                    {
                        "eq": ir.count_where(ir.col("f").eq(0.1)),
                        "near": ir.count_where(ir.col("f").near(0.1, within=1e-8)),
                        "add": ir.maximum(ir.col("f") + 0.1),
                    }
                )
            )
            assert result.errors == {}
            assert result.values == {
                "eq": 0,
                "near": 1,
                "add": 0.10000000149011612 + 0.1,
            }

    @pytest.mark.parametrize("empty", [False, True])
    def test_scalars_scopes_and_empty_identities(
        self, sqlserver_connection_string: str, empty: bool
    ) -> None:
        rows: list[dict[str, Any]] = (
            []
            if empty
            else [
                {
                    "id": 1,
                    "s": "A",
                    "n": 1,
                    "active": True,
                    "d": Decimal("1.10"),
                    "f": 0.1,
                },
                {
                    "id": 2,
                    "s": "A",
                    "n": 2,
                    "active": False,
                    "d": Decimal("2.20"),
                    "f": 1e308,
                },
                {"id": 3, "s": "a ", "n": None, "active": None, "d": None, "f": -1e308},
                {
                    "id": 4,
                    "s": None,
                    "n": -1,
                    "active": True,
                    "d": Decimal("-1.00"),
                    "f": None,
                },
            ]
        )
        with (
            native_table(
                sqlserver_connection_string,
                "id int, s nvarchar(40), n bigint, active bit, "
                "d decimal(10,2), f float",
                [tuple(r.values()) for r in rows],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            c = ir.col
            expressions = [
                ir.lit(True),
                ir.lit(False),
                c("active"),
                ~c("active"),
                c("active") & ~c("active"),
                c("active") | ~c("active"),
                c("active").is_null(),
                c("s").is_in([]),
                c("s").is_in(["A", "a"]),
                c("s").between("A", "b"),
                c("s").str_len().eq(2),
                ir.count_true(c("active"), c("n").is_null()).eq(1),
                ir.count_true().eq(0),
                ir.is_duplicated(c("s")),
                ir.is_duplicated(c("s"), c("active")),
                ir.is_duplicated(ir.is_duplicated(c("s"))),
                (c("n") + 1).gt(1),
                (c("d") + Decimal("1.00")).gt(Decimal("2.00")),
                c("f").near(0.1, within=0),
            ]
            comparisons: list[tuple[str, ir.LiteralValue]] = [
                ("s", "A"),
                ("n", 0),
                ("active", True),
                ("d", Decimal("1.10")),
                ("f", 0.1),
            ]
            for op in ir.CompareOp:
                for column, value in comparisons:
                    expressions.append(ir.Compare(op, c(column), ir.lit(value)))
            nodes: list[ir.Agg] = [
                ir.row_count(),
                *[ir.count_where(e) for e in expressions],
            ]
            for name in ("s", "n", "active", "d", "f"):
                nodes.extend(
                    agg(c(name))
                    for agg in (ir.count, ir.n_unique, ir.minimum, ir.maximum)
                )
            nodes.extend(ir.mean(c(name)) for name in ("n", "d", "f"))
            for scope in (None, c("active")):
                selected = (
                    rows if scope is None else [r for r in rows if r["active"] is True]
                )
                for start in range(0, len(nodes), 10):
                    metrics = {
                        str(i): n for i, n in enumerate(nodes[start : start + 10])
                    }
                    plan = Plan(
                        metrics,
                        scopes={} if scope is None else dict.fromkeys(metrics, scope),
                    )
                    checked = typecheck.check_plan(plan, execution.schema)
                    result = checked.completed(execution.compute(checked.plan))
                    assert result.errors == {}
                    for key, node in metrics.items():
                        resolved = typecheck.resolve(node, execution.schema)
                        if isinstance(node, ir.Mean):
                            inputs = [
                                reference.evaluate(node.operand, selected, i)
                                for i in range(len(selected))
                            ]
                            assert within_mean_accuracy(result.values[key], inputs)
                        else:
                            assert same(
                                result.values[key],
                                reference.aggregate(resolved, selected),
                            ), str(node)

    def test_unicode_padding_and_string_order(
        self, sqlserver_connection_string: str
    ) -> None:
        strings = [
            None,
            "",
            "a",
            "a ",
            "a  ",
            "A",
            "á",
            "a\x00",
            "a\x00 ",
            "😀",
            "\uffff",
            "é",
            "é",
            " ",
            "a",
        ]
        with (
            native_table(
                sqlserver_connection_string,
                "id int, s nvarchar(max)",
                list(enumerate(strings)),
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            c = ir.col("s")
            nodes: list[ir.Agg] = [
                ir.n_unique(c),
                ir.minimum(c),
                ir.maximum(c),
                ir.maximum(c.str_len()),
                ir.count_where(ir.is_duplicated(c)),
            ]
            nodes.extend(
                ir.count_where(ir.Compare(op, c, ir.lit(s)))
                for s in strings
                if s is not None
                for op in ir.CompareOp
            )
            rows = [{"s": s} for s in strings]
            for node in nodes:
                result = execution.compute(Plan({"x": node}))
                assert result.errors == {}
                assert same(result.values["x"], reference.aggregate(node, rows)), str(
                    node
                )

    def test_dates_and_exact_temporal_transport(
        self, sqlserver_connection_string: str
    ) -> None:
        strings = [
            None,
            "2024-02-29",
            "2023-02-29",
            "0000-01-01",
            "0001-01-01",
            "9999-12-31",
            "2024-1-01",
            "2024-01-01 ",
            "\uff12\uff10\uff12\uff14-01-01",
        ]
        with (
            native_table(
                sqlserver_connection_string,
                "id int, s nvarchar(40), d date, ts datetime2(6), t time(6)",
                [
                    (
                        i,
                        s,
                        date(2024, 2, 29),
                        datetime(2024, 2, 29, 12, 1, 2, 123456),
                        time(12, 1, 2, 123456),
                    )
                    for i, s in enumerate(strings)
                ],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            metrics = {
                "valid": ir.count_where(ir.col("s").is_valid_date()),
                "d": ir.minimum(ir.col("d")),
                "ts": ir.minimum(ir.col("ts")),
                "t": ir.minimum(ir.col("t")),
            }
            result = execution.compute(Plan(metrics))
            assert result.errors == {}
            assert result.values == {
                "valid": 3,
                "d": date(2024, 2, 29),
                "ts": datetime(2024, 2, 29, 12, 1, 2, 123456),
                "t": time(12, 1, 2, 123456),
            }
