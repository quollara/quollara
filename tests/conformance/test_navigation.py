"""Nested navigation preserves one value per original row at every depth."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import given
from hypothesis import strategies as st
from support.runtime import compute

import quollara as qa
from quollara.core import ir, reference
from quollara.core.runtime import Plan, Runtime

from .test_expressions import assert_expression, assert_predicate


class TestNavigation:
    @pytest.mark.parametrize("depth", [1, 4, 12])
    def test_struct_and_list_steps_can_alternate_recursively(
        self, runtime: Runtime, depth: int
    ) -> None:
        dtype: pa.DataType = pa.int64()
        present: Any = 11
        missing: Any = None
        path: ir.Expr = ir.col("root")
        for _ in range(depth):
            dtype = pa.struct([("items", pa.list_(dtype))])
            present = {"items": [present]}
            missing = {"items": [missing]}
            path = path.field("items").list_get(0)
        table = pa.table({"root": pa.array([present, missing, None], type=dtype)})
        assert_expression(runtime, table, path, [11, None, None])

    @pytest.mark.parametrize("depth", [1, 3, 8, 16, 32])
    def test_struct_paths_preserve_nulls_at_each_depth(
        self, runtime: Runtime, depth: int
    ) -> None:
        dtype: pa.DataType = pa.int64()
        path: ir.Expr = ir.col("root")
        for _ in range(depth):
            dtype = pa.struct([("child", dtype)])
            path = path.field("child")
        values: list[Any] = []
        for null_at in range(depth + 1):
            value: Any = None
            for _ in range(null_at):
                value = {"child": value}
            values.append(value)
        present: Any = 7
        for _ in range(depth):
            present = {"child": present}
        values.append(present)
        table = pa.table({"root": pa.array(values, type=dtype)})
        assert_expression(runtime, table, path, [None] * (depth + 1) + [7])
        assert_predicate(runtime, table, path.gt(0), [None] * (depth + 1) + [True])

    @pytest.mark.parametrize("index", [0, 1, -1, -2, 2**63 - 1, -(2**63)])
    def test_mixed_paths_keep_parent_rows_and_null_elements(
        self, runtime: Runtime, index: int
    ) -> None:
        dtype = pa.struct(
            [("groups", pa.list_(pa.struct([("values", pa.list_(pa.int64()))])))]
        )
        values: list[Any] = [
            None,
            {"groups": None},
            {"groups": []},
            {"groups": [None]},
            {"groups": [{"values": None}]},
            {"groups": [{"values": []}]},
            {"groups": [{"values": [3, None]}]},
        ]
        table = pa.table({"root": pa.array(values, type=dtype)})
        array = ir.col("root").field("groups").list_get(0).field("values")
        expected = 3 if index in (0, -2) else None
        assert_expression(
            runtime, table, array.list_get(index), [None] * 6 + [expected]
        )
        assert_expression(runtime, table, array.list_len(), [None] * 5 + [0, 2])

    @pytest.mark.parametrize(
        "dtype",
        [pa.list_(pa.int64()), pa.large_list(pa.int64()), pa.list_(pa.int64(), 2)],
    )
    def test_list_storage_families_share_length_and_index_semantics(
        self, runtime: Runtime, dtype: pa.DataType
    ) -> None:
        table = pa.table({"x": pa.array([None, [1, None], [3, 4]], type=dtype)})
        assert_expression(runtime, table, ir.col("x").list_len(), [None, 2, 2])
        assert_expression(runtime, table, ir.col("x").list_get(-1), [None, None, 4])

    def test_names_with_dots_remain_literal(self, runtime: Runtime) -> None:
        table = pa.table({"a.b": [{"c.d": 3}], "a": [{"b": {"c": 4}}]})
        assert_expression(runtime, table, ir.col("a.b").field("c.d"), [3])
        assert_expression(runtime, table, ir.col("a").field("b").field("c"), [4])

    def test_nested_numeric_and_temporal_values_keep_exact_types(
        self, runtime: Runtime
    ) -> None:
        dtype = pa.struct(
            [
                ("amount", pa.decimal128(10, 2)),
                ("f", pa.float32()),
                ("at", pa.timestamp("ms", "America/Toronto")),
            ]
        )
        noon = datetime(2026, 1, 1, 12, tzinfo=UTC)
        table = pa.table(
            {
                "x": pa.array(
                    [{"amount": Decimal("1.10"), "f": 16777216, "at": noon}, None],
                    type=dtype,
                )
            }
        )
        x = ir.col("x")
        assert_predicate(
            runtime,
            table,
            (x.field("amount") + x.field("amount")).eq(2.20),
            [True, None],
        )
        assert_predicate(runtime, table, x.field("f").lt(16777217.0), [True, None])
        later = noon.astimezone(timezone(timedelta(hours=-5))) + timedelta(
            microseconds=500
        )
        assert_predicate(runtime, table, x.field("at").lt(later), [True, None])

    def test_windows_scopes_and_empty_inputs_keep_their_cardinality(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {
                "x": [{"key": "a"}, {"key": "a"}, {"key": "b"}],
                "active": [True, False, True],
            }
        )
        key = ir.col("x").field("key")
        plan = Plan(
            {
                "all": ir.count_where(ir.is_duplicated(key)),
                "scoped": ir.count_where(ir.is_duplicated(key)),
            },
            scopes={"scoped": ir.col("active")},
        )
        assert compute(runtime, table, plan).values == {"all": 2, "scoped": 0}
        empty = table.slice(0, 0)
        assert compute(
            runtime, empty, Plan({"n": ir.count(key), "min": ir.minimum(key)})
        ).values == {"n": 0, "min": None}

    def test_skips_report_the_missing_leaf(self, runtime: Runtime) -> None:
        condition = ir.col("customer").field("email").str_len().gt(0)
        suite = qa.Suite(
            "nested",
            dataset=qa.sources.InMemory(
                {"customer": [{"email": None}, {"email": "ok"}]}
            ),
            checks=[qa.rules.Satisfies(condition)],
        )
        result = qa.run(suite, runtime=runtime)
        assert result.checks[0].missing_columns == ("col('customer').field('email')",)
        assert qa.testing.evaluate(
            suite.checks[0], [{"customer": {"email": None}}]
        ).skipped == (0,)

    @given(
        values=st.lists(
            st.none() | st.lists(st.none() | st.integers(-10, 10), max_size=5),
            max_size=8,
        ),
        index=st.integers(-8, 8),
    )
    def test_generated_list_navigation_matches_plain_python(
        self, runtime: Runtime, values: list[list[int | None] | None], index: int
    ) -> None:
        table = pa.table({"x": pa.array(values, type=pa.list_(pa.int64()))})
        node = ir.col("x").list_get(index)
        expected = [
            None
            if value is None or not -len(value) <= index < len(value)
            else value[index]
            for value in values
        ]
        assert [
            reference.evaluate(node, table.to_pylist(), i) for i in range(len(values))
        ] == expected
        assert_expression(runtime, table, node, expected)
