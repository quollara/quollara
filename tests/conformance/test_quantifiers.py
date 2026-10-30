"""Portable list predicates retain parent cardinality and lexical bindings."""

from collections.abc import Callable
from datetime import UTC, datetime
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

from .test_expressions import assert_predicate


def quantify(
    operand: ir.Expr, predicate: Callable[[ir.Expr], ir.Expr], all_: bool
) -> ir.Expr:
    return operand.list_all(predicate) if all_ else operand.list_any(predicate)


class TestListAll:
    @pytest.mark.parametrize("correlated", [False, True])
    def test_three_valued_truth_table(self, runtime: Runtime, correlated: bool) -> None:
        values = [None, [], [None], [1], [-1], [1, None], [-1, None], [1, -1]]
        table = pa.table(
            {"x": pa.array(values, type=pa.list_(pa.int64())), "cut": [0] * 8}
        )
        cut = ir.col("cut") if correlated else ir.lit(0)
        assert_predicate(
            runtime,
            table,
            ir.col("x").list_all(lambda x: x.gt(cut)),
            [None, True, None, True, False, None, False, False],
        )

    def test_explicit_presence_makes_missing_elements_fail(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"x": [[1, None], [1], [], None]})
        expr = ir.col("x").list_all(lambda x: x.is_not_null() & x.gt(0))
        assert_predicate(runtime, table, expr, [False, True, True, None])


class TestListAny:
    @pytest.mark.parametrize("correlated", [False, True])
    def test_three_valued_truth_table(self, runtime: Runtime, correlated: bool) -> None:
        values = [None, [], [None], [1], [-1], [1, None], [-1, None], [1, -1]]
        table = pa.table(
            {"x": pa.array(values, type=pa.list_(pa.int64())), "cut": [0] * 8}
        )
        cut = ir.col("cut") if correlated else ir.lit(0)
        assert_predicate(
            runtime,
            table,
            ir.col("x").list_any(lambda x: x.gt(cut)),
            [None, False, None, True, False, True, None, True],
        )


class TestQuantifierComposition:
    @pytest.mark.parametrize("depth", [1, 2, 5, 12])
    @pytest.mark.parametrize("all_", [True, False])
    def test_recursive_predicates(
        self, runtime: Runtime, depth: int, all_: bool
    ) -> None:
        dtype: pa.DataType = pa.int64()
        value: Any = 1
        for _ in range(depth):
            dtype = pa.list_(pa.struct([("values", dtype)]))
            value = [{"values": value}]
        table = pa.table({"root": pa.array([value, None, []], type=dtype)})

        def predicate(expr: ir.Expr, level: int) -> ir.Expr:
            if level == 0:
                return expr.gt(0)
            return quantify(
                expr, lambda x: predicate(x.field("values"), level - 1), all_
            )

        assert_predicate(
            runtime, table, predicate(ir.col("root"), depth), [True, None, all_]
        )

    def test_inner_body_can_reference_outer_elements_and_parent_columns(
        self, runtime: Runtime
    ) -> None:
        dtype = pa.list_(
            pa.struct([("cut", pa.int64()), ("values", pa.list_(pa.int64()))])
        )
        table = pa.table(
            {
                "x": pa.array(
                    [
                        [{"cut": 2, "values": [1, 3]}, {"cut": 4, "values": [5]}],
                        [{"cut": 2, "values": [1]}, {"cut": 4, "values": [5]}],
                        [],
                        None,
                        [{"cut": None, "values": [3]}],
                    ],
                    type=dtype,
                ),
                "floor": [0, 0, 0, 0, 0],
            }
        )
        expr = ir.col("x").list_all(
            lambda outer: outer.field("values").list_any(
                lambda inner: inner.gt(outer.field("cut")) & inner.gt(ir.col("floor"))
            )
        )
        assert_predicate(runtime, table, expr, [True, False, True, None, None])

    @pytest.mark.parametrize("all_", [False, True])
    @pytest.mark.parametrize("constant", [False, True])
    def test_constant_bodies_keep_empty_identities(
        self, runtime: Runtime, all_: bool, constant: bool
    ) -> None:
        table = pa.table(
            {"x": pa.array([None, [], [None], [1, 2]], type=pa.list_(pa.int64()))}
        )
        assert_predicate(
            runtime,
            table,
            quantify(ir.col("x"), lambda _: ir.lit(constant), all_),
            [None, all_, constant, constant],
        )

    @pytest.mark.parametrize(
        "dtype",
        [pa.list_(pa.int64()), pa.large_list(pa.int64()), pa.list_(pa.int64(), 2)],
    )
    def test_all_arrow_list_storage_families(
        self, runtime: Runtime, dtype: pa.DataType
    ) -> None:
        table = pa.table({"x": pa.array([None, [1, None], [2, 3]], type=dtype)})
        assert_predicate(
            runtime, table, ir.col("x").list_all(lambda x: x.gt(0)), [None, None, True]
        )

    @pytest.mark.parametrize(
        ("dtype", "values", "literal"),
        [
            (pa.decimal128(10, 2), [Decimal("0.10"), Decimal("0.11")], 0.1),
            (pa.float32(), [0.1, 0.2], 0.1),
            (
                pa.timestamp("ms", "UTC"),
                [datetime(2024, 1, 1, tzinfo=UTC)],
                datetime(2024, 1, 1, 0, 0, 0, 500, tzinfo=UTC),
            ),
        ],
    )
    def test_elements_keep_exact_comparison_types(
        self, runtime: Runtime, dtype: pa.DataType, values: list[Any], literal: Any
    ) -> None:
        table = pa.table({"x": pa.array([values], type=pa.list_(dtype))})
        expected = dtype == pa.decimal128(10, 2)
        assert_predicate(
            runtime, table, ir.col("x").list_any(lambda x: x.eq(literal)), [expected]
        )

    @pytest.mark.parametrize("all_", [False, True])
    def test_error_is_not_masked_by_a_decisive_element(
        self, runtime: Runtime, all_: bool
    ) -> None:
        table = pa.table({"x": [[0, 2**63 - 1]]})
        expr = quantify(ir.col("x"), lambda x: (x + x).gt(-1 if not all_ else 0), all_)
        with pytest.raises(reference.RowFailure):
            reference.evaluate(expr, table.to_pylist(), 0)
        result = compute(
            runtime, table, Plan({"bad": ir.count_where(expr), "good": ir.row_count()})
        )
        assert set(result.errors) == {"bad"}
        assert result.values == {"good": 1}

    @pytest.mark.parametrize("all_", [False, True])
    def test_no_body_evaluation_without_actual_elements(
        self, runtime: Runtime, all_: bool
    ) -> None:
        table = pa.table({"x": pa.array([None, []], type=pa.list_(pa.int64()))})
        expr = quantify(
            ir.col("x"), lambda _: (ir.lit(2**63 - 1) + ir.lit(1)).gt(0), all_
        )
        assert_predicate(runtime, table, expr, [None, all_])
        assert_predicate(runtime, table.slice(0, 0), expr, [])

    def test_scopes_and_missing_diagnostics_capture_original_parent_rows(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"id": [1, 2, 3, 4], "x": [[1, None], [-1], [-1], []]})
        expr = ir.col("x").list_all(lambda x: x.gt(0))
        suite = qa.Suite(
            "arrays",
            dataset=qa.sources.InMemory(table),
            checks=[
                qa.rules.Satisfies(expr, name="positive", where=ir.col("id").lt(4))
            ],
        )
        result = qa.run(suite, runtime=runtime)
        assert result.checks[0].skipped == 1
        assert result.checks[0].failing == 2
        assert result.checks[0].missing_columns == (str(expr),)
        scoped = compute(
            runtime,
            table,
            Plan(
                {"false": ir.count_where(~expr)},
                failing_rows={"captured": ~expr},
                scopes={"false": ir.col("id").lt(3), "captured": ir.col("id").lt(3)},
            ),
        )
        assert scoped.values == {"false": 1}
        assert scoped.errors == {}

    @given(
        st.lists(
            st.one_of(
                st.none(),
                st.lists(st.one_of(st.none(), st.integers(-5, 5)), max_size=8),
            ),
            max_size=8,
        )
    )
    def test_generated_arrays_agree_with_independent_truth_table(
        self, runtime: Runtime, arrays: list[list[int | None] | None]
    ) -> None:
        table = pa.table({"x": pa.array(arrays, type=pa.list_(pa.int64()))})
        for all_ in (False, True):
            expected: list[bool | None] = []
            for items in arrays:
                if items is None:
                    expected.append(None)
                else:
                    values = [None if value is None else value > 0 for value in items]
                    decisive = not all_
                    expected.append(
                        decisive
                        if decisive in values
                        else None
                        if None in values
                        else all_
                    )
            assert_predicate(
                runtime, table, quantify(ir.col("x"), lambda x: x.gt(0), all_), expected
            )

    def test_three_scopes_can_capture_selected_fields_with_colliding_names(
        self, runtime: Runtime
    ) -> None:
        dtype = pa.list_(
            pa.struct(
                [
                    ("cut", pa.int64()),
                    (
                        "groups",
                        pa.list_(
                            pa.struct(
                                [("cut", pa.int64()), ("values", pa.list_(pa.int64()))]
                            )
                        ),
                    ),
                ]
            )
        )
        arrays: list[Any] = [
            [{"cut": 1, "groups": [{"cut": 2, "values": [3, 4]}]}],
            [{"cut": 1, "groups": [{"cut": 2, "values": [3, None]}]}],
            [{"cut": 4, "groups": [{"cut": 2, "values": [3]}]}],
            [],
            None,
            [{"cut": 1, "groups": []}],
            [{"cut": None, "groups": [{"cut": None, "values": []}]}],
        ]
        table = pa.table(
            {"x": pa.array(arrays, type=dtype), "_capture": [{"limit.value": 0}] * 7}
        )
        expr = ir.col("x").list_all(
            lambda outer: outer.field("groups").list_any(
                lambda middle: middle.field("values").list_all(
                    lambda inner: (
                        inner.gt(outer.field("cut"))
                        & inner.gt(middle.field("cut"))
                        & inner.gt(ir.col("_capture").field("limit.value"))
                    )
                )
            )
        )
        assert_predicate(
            runtime, table, expr, [True, None, False, True, None, False, True]
        )

    def test_decimal_element_arithmetic_keeps_scale_with_parent_references(
        self, runtime: Runtime
    ) -> None:
        dtype = pa.decimal128(10, 2)
        table = pa.table(
            {
                "x": pa.array(
                    [[Decimal("0.10"), Decimal("0.20")], [None], [], None],
                    type=pa.list_(dtype),
                ),
                "cut": pa.array([Decimal("0.30")] * 4, type=dtype),
            }
        )
        expr = ir.col("x").list_any(lambda item: (item + item).gt(ir.col("cut")))
        assert_predicate(runtime, table, expr, [True, None, False, None])

    @pytest.mark.parametrize("all_", [False, True])
    def test_constant_arithmetic_inside_element_predicates_obeys_actual_cardinality(
        self, runtime: Runtime, all_: bool
    ) -> None:
        expr = quantify(
            ir.col("x"),
            lambda x: x.is_not_null() & (ir.lit(2**63 - 1) + ir.lit(1)).gt(0),
            all_,
        )
        empty = pa.table({"x": pa.array([None, []], type=pa.list_(pa.int64()))})
        assert_predicate(runtime, empty, expr, [None, all_])
        present = pa.table({"x": pa.array([[None]], type=pa.list_(pa.int64()))})
        with pytest.raises(reference.RowFailure):
            reference.evaluate(expr, present.to_pylist(), 0)
        result = compute(runtime, present, Plan({"bad": ir.count_where(expr)}))
        assert set(result.errors) == {"bad"}
