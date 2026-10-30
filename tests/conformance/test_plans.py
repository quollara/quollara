from decimal import Decimal

import polars as pl
import pyarrow as pa
import pytest
from support.errors import messages, typed
from support.nodes import UnknownExpr
from support.runtime import compute

from quollara.core import ir
from quollara.core.errors import ErrorType, SourceError
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

LICENCES = pa.table(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677"],
        "Ward": [5, 25, None],
        "Active": [True, None, False],
    }
)


ROWS = ir.row_count()
OVERFLOW = (ErrorType.INVALID_DATA, "add result does not fit signed Int64")


class TestValues:
    def test_row_count_is_reported_for_an_empty_plan(self, runtime: Runtime) -> None:
        result = compute(runtime, LICENCES, Plan(metrics={}))

        assert result.row_count == 3
        assert result.values == {}
        assert result.errors == {}

    def test_every_plan_key_is_either_a_value_or_an_error(
        self, runtime: Runtime
    ) -> None:
        plan = Plan(
            metrics={
                "ok_rows": ROWS,
                "ok_nulls": ir.count_where(ir.col("Ward").is_null()),
                "missing": ir.count(ir.col("nope")),
                "not_boolean": ir.count_where(ir.col("Ward")),
            }
        )

        result = compute(runtime, LICENCES, plan)

        assert set(result.values) == {"ok_rows", "ok_nulls"}
        assert set(result.errors) == {"missing", "not_boolean"}


class TestErrors:
    @pytest.mark.parametrize(
        ("bad_metric", "message"),
        [
            pytest.param(
                ir.count(ir.col("Licence Number")),
                (ErrorType.NOT_FOUND, "column 'Licence Number' not found"),
                id="missing_column",
            ),
            pytest.param(
                ir.count_where(ir.col("Ward").is_null() & ir.col("Phone").is_null()),
                (ErrorType.NOT_FOUND, "column 'Phone' not found"),
                id="missing_column_nested",
            ),
            pytest.param(
                ir.count_where(ir.col("Ward")),
                (
                    ErrorType.INVALID_DEFINITION,
                    "count_where expects a boolean, but col('Ward') is int64",
                ),
                id="integer_predicate",
            ),
            pytest.param(
                ir.count_where(~ir.col("Ward")),
                (
                    ErrorType.INVALID_DEFINITION,
                    "~ expects a boolean, but col('Ward') is int64",
                ),
                id="not_on_integer",
            ),
            pytest.param(
                ir.count_where(ir.col("Active") & ir.col("Ward")),
                (
                    ErrorType.INVALID_DEFINITION,
                    "& expects a boolean, but col('Ward') is int64",
                ),
                id="and_with_integer",
            ),
            pytest.param(
                ir.count_where(ir.col("Ward").ge("1")),
                (
                    ErrorType.INVALID_DEFINITION,
                    "ge cannot compare col('Ward') (int64) with '1' (string)",
                ),
                id="incomparable",
            ),
            pytest.param(
                ir.count_where(ir.col("Ward").matches("^5")),
                (
                    ErrorType.INVALID_DEFINITION,
                    "matches expects a string, but col('Ward') is int64",
                ),
                id="matches_on_integer",
            ),
            pytest.param(
                ir.count_where(UnknownExpr()),
                (
                    ErrorType.INVALID_DEFINITION,
                    "IR node 'UnknownExpr' has no type rule",
                ),
                id="node_without_type_rule",
            ),
        ],
    )
    def test_invalid_metric_is_an_error_and_others_still_compute(
        self, runtime: Runtime, bad_metric: ir.Agg, message: tuple[ErrorType, str]
    ) -> None:
        plan = Plan(metrics={"bad": bad_metric, "rows": ROWS})

        result = compute(runtime, LICENCES, plan)

        assert result.values == {"rows": 3}
        assert typed(result.errors) == {"bad": message}

    def test_a_plan_entry_that_is_not_ir_is_its_own_error(
        self, runtime: Runtime
    ) -> None:
        # Suites reject these; a plan built by hand can still hold anything.
        plan = Plan(
            metrics={"rows": ROWS, "not_ir": False},  # type: ignore[dict-item]
            failing_rows={"bad_condition": False},  # type: ignore[dict-item]
        )

        result = compute(runtime, LICENCES, plan)

        assert result.values == {"rows": 3}
        assert messages(result.errors) == {
            "not_ir": "could not type-check (TypeError)",
            "bad_condition": "could not type-check (TypeError)",
        }

    def test_overflow_is_isolated_from_unrelated_metrics_and_evidence(
        self,
        runtime: Runtime,
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0], "b": [1, 1], "name": [None, "ok"]})
        condition = (ir.col("a") + ir.col("b")).gt(0)
        result = compute(
            runtime,
            table,
            Plan(
                {
                    "arithmetic": ir.count_where(condition),
                    "rows": ir.row_count(),
                    "names": ir.count(ir.col("name")),
                },
                failing_rows={
                    "bad_arithmetic": ~condition,
                    "missing_name": ir.col("name").is_null(),
                },
            ),
        )
        assert result.values == {"rows": 2, "names": 1}
        # The same words on every runtime, as the IR defines the overflow.
        assert typed(result.errors) == {
            "arithmetic": OVERFLOW,
            "bad_arithmetic": OVERFLOW,
        }
        assert result.failing_rows is not None
        assert set(result.failing_rows.indices) == {"missing_name"}
        assert result.failing_rows.rows.column("name").to_pylist() == [None]

    def test_a_row_the_scope_fails_on_is_left_out_of_its_keys(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0]})
        result = compute(
            runtime,
            table,
            Plan(
                {"scoped": ir.row_count(), "whole": ir.row_count()},
                failing_rows={"scoped_rows": ir.col("a").is_not_null()},
                scopes=dict.fromkeys(
                    ["scoped", "scoped_rows"], (ir.col("a") + 1).gt(0)
                ),
            ),
        )
        assert result.values == {"scoped": 1, "whole": 2}
        assert result.errors == {}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.column("a").to_pylist() == [0]

    @pytest.mark.parametrize("scope_failure", [False, True])
    def test_zero_limit_error_is_detected_without_another_failed_query(
        self, runtime: Runtime, scope_failure: bool
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0]})
        overflow = (ir.col("a") + 1).gt(0)
        result = compute(
            runtime,
            table,
            Plan(
                {},
                failing_rows={"bad": ir.lit(True) if scope_failure else overflow},
                failing_rows_limit=0,
                scopes={"bad": overflow} if scope_failure else {},
            ),
        )
        # A row the scope fails on is left out; the condition must not fail.
        assert typed(result.errors) == ({} if scope_failure else {"bad": OVERFLOW})
        assert result.failing_rows is not None
        indices = result.failing_rows.indices
        assert {key: value.to_pylist() for key, value in indices.items()} == (
            {"bad": []} if scope_failure else {}
        )


class TestFailingRows:
    def test_are_captured_once_with_the_source_schema(
        self,
        runtime: Runtime,
    ) -> None:
        plan = Plan(
            metrics={"rows": ROWS},
            failing_rows={
                "licence": ir.col("Licence No.").is_null(),
                "ward": ir.col("Ward").ge(25),
                "ill_typed": ir.col("Ward"),
            },
        )

        result = compute(runtime, LICENCES, plan)

        failing = result.failing_rows
        assert failing is not None
        assert failing.rows.to_pylist() == [
            {"Licence No.": None, "Ward": 25, "Active": None}
        ]
        assert {k: v.to_pylist() for k, v in failing.indices.items()} == {
            "licence": [0],
            "ward": [0],
        }
        assert typed(result.errors) == {
            "ill_typed": (
                ErrorType.INVALID_DEFINITION,
                "failing_rows expects a boolean, but col('Ward') is int64",
            )
        }
        assert result.values == {"rows": 3}

    def test_keep_view_types_from_the_source(self, runtime: Runtime) -> None:
        # Arrow exported by Polars uses view types that pyarrow cannot take from.
        frame = pl.DataFrame({"tags": [["a"], None], "s": ["a", None]})
        table = InMemory(frame).snapshot().table
        plan = Plan(metrics={}, failing_rows={"null_s": ir.col("s").is_null()})

        failing = compute(runtime, table, plan).failing_rows

        assert failing is not None
        assert failing.rows.schema == table.schema
        assert failing.rows.to_pylist() == [{"tags": None, "s": None}]

    def test_match_the_count_where_simplification_would_differ(
        self,
        runtime: Runtime,
    ) -> None:
        # Polars simplifies x & ~x to false when it filters on the expression,
        # but it is null where x is null.
        active = ir.col("Active")
        condition = (active & ~active).is_null()
        plan = Plan(
            metrics={"count": ir.count_where(condition)},
            failing_rows={"failing": condition},
        )

        result = compute(runtime, LICENCES, plan)

        # Active is [True, None, False]: only the second row has a null condition.
        assert result.values == {"count": 1}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.column("Ward").to_pylist() == [25]

    def test_a_limit_of_zero_captures_nothing(self, runtime: Runtime) -> None:
        plan = Plan(
            metrics={},
            failing_rows={"licence": ir.col("Licence No.").is_null()},
            failing_rows_limit=0,
        )

        failing = compute(runtime, LICENCES, plan).failing_rows

        assert failing is not None
        assert failing.rows.num_rows == 0
        assert failing.indices["licence"].to_pylist() == []

    def test_no_failing_rows_requested_means_none_captured(
        self, runtime: Runtime
    ) -> None:
        assert (
            compute(runtime, LICENCES, Plan(metrics={"rows": ROWS})).failing_rows
            is None
        )

    def test_zero_evidence_limit_still_validates_predicates(
        self,
        runtime: Runtime,
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0], "unknown": [None, None]})
        overflow = (ir.col("a") + 1).gt(0)
        result = compute(
            runtime,
            table,
            Plan(
                {},
                failing_rows={
                    "bad_scope": ir.col("a").gt(0),
                    "bad_predicate": overflow,
                    "healthy": ir.lit(True),
                    "safe_subset": overflow,
                    "unknown": ir.col("unknown"),
                },
                failing_rows_limit=0,
                scopes={"bad_scope": overflow, "safe_subset": ir.col("a").eq(0)},
            ),
        )
        assert result.row_count == 2
        assert result.values == {}
        assert typed(result.errors) == {"bad_predicate": OVERFLOW}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.schema == table.schema
        assert result.failing_rows.rows.num_rows == 0
        assert {
            key: value.to_pylist() for key, value in result.failing_rows.indices.items()
        } == {"bad_scope": [], "healthy": [], "safe_subset": [], "unknown": []}

    def test_zero_evidence_limit_validates_without_inventing_rows_on_empty_input(
        self,
        runtime: Runtime,
    ) -> None:
        table = pa.table({"a": pa.array([], pa.int64())})
        condition = (ir.col("a") + 1).gt(0)
        result = compute(
            runtime,
            table,
            Plan(
                {},
                failing_rows={"empty": condition},
                failing_rows_limit=0,
                scopes={"empty": condition},
            ),
        )
        assert result.row_count == 0
        assert result.errors == {}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.schema == table.schema
        assert result.failing_rows.rows.num_rows == 0
        assert result.failing_rows.indices["empty"].to_pylist() == []


class TestScopes:
    def test_a_scope_counts_duplicates_among_its_own_rows(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {"sku": ["A", "A", "B", "B"], "status": ["paid", "new", "paid", "paid"]}
        )
        paid = ir.col("status").eq("paid")
        duplicated = ir.count_where(ir.is_duplicated(ir.col("sku")))
        plan = Plan(
            metrics={"all": duplicated, "paid": duplicated}, scopes={"paid": paid}
        )

        result = compute(runtime, table, plan)

        # Across all rows both pairs repeat; among paid rows only B does.
        assert result.values == {"all": 4, "paid": 2}

    def test_a_row_its_scope_cannot_decide_is_left_out(self, runtime: Runtime) -> None:
        plan = Plan(metrics={"rows": ROWS}, scopes={"rows": ir.col("Active")})

        result = compute(runtime, LICENCES, plan)

        # Active is [True, None, False]: only the first row is in scope.
        assert result.values == {"rows": 1}

    def test_scoped_failing_rows_are_positions_in_the_whole_table(
        self, runtime: Runtime
    ) -> None:
        plan = Plan(
            metrics={},
            failing_rows={"no_licence": ir.col("Licence No.").is_null()},
            scopes={"no_licence": ir.col("Ward").ge(10)},
        )

        result = compute(runtime, LICENCES, plan)

        failing = result.failing_rows
        assert failing is not None
        assert failing.rows.column("Ward").to_pylist() == [25]
        assert failing.indices["no_licence"].to_pylist() == [0]

    @pytest.mark.parametrize(
        ("scope", "message"),
        [
            (
                ir.col("Ward"),
                (
                    ErrorType.INVALID_DEFINITION,
                    "where= expects a boolean, but col('Ward') is int64",
                ),
            ),
            (
                ir.col("nope").is_null(),
                (ErrorType.NOT_FOUND, "where=: column 'nope' not found"),
            ),
            (
                ir.col("Ward").matches("^1"),
                (
                    ErrorType.INVALID_DEFINITION,
                    "where=: matches expects a string, but col('Ward') is int64",
                ),
            ),
        ],
        ids=["not-boolean", "missing-column", "ill-typed"],
    )
    def test_a_scope_that_cannot_be_computed_is_the_error_of_its_keys(
        self, runtime: Runtime, scope: ir.Expr, message: tuple[ErrorType, str]
    ) -> None:
        plan = Plan(
            metrics={"scoped": ROWS, "whole": ROWS},
            failing_rows={"condition": ir.col("Ward").is_null()},
            scopes={"scoped": scope, "condition": scope},
        )

        result = compute(runtime, LICENCES, plan)

        assert result.values == {"whole": 3}
        assert typed(result.errors) == {"scoped": message, "condition": message}

    def test_a_scope_keeps_its_null_rows_where_simplification_would_drop_them(
        self,
        runtime: Runtime,
    ) -> None:
        # Polars simplifies x & ~x to false when it filters on the expression,
        # but it is null where x is null. A
        # row count alone would not show it: Polars turns filter-then-count into
        # a sum of the condition, so a column is counted too.
        active = ir.col("Active")
        scope = (active & ~active).is_null()
        plan = Plan(
            metrics={"rows": ROWS, "wards": ir.count(ir.col("Ward"))},
            failing_rows={"any": ir.col("Ward").is_not_null()},
            scopes={"rows": scope, "wards": scope, "any": scope},
        )

        result = compute(runtime, LICENCES, plan)

        # Only the second row, where Active is missing, is in scope; Ward is 25.
        assert result.values == {"rows": 1, "wards": 1}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.column("Ward").to_pylist() == [25]

    def test_a_scope_and_its_failing_rows_read_the_same_decimal_literal(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {
                "x": pa.array(
                    [Decimal("0.1"), Decimal("0.100000000000000001"), None],
                    pa.decimal128(20, 18),
                )
            }
        )
        predicate = ir.col("x").eq(0.1)
        result = compute(
            runtime,
            table,
            Plan(
                {"rows": ir.row_count(), "matches": ir.count_where(predicate)},
                failing_rows={"matched": predicate},
                scopes={"rows": predicate, "matches": predicate, "matched": predicate},
            ),
        )
        assert result.errors == {}
        assert result.values == {"rows": 1, "matches": 1}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.to_pylist() == [{"x": Decimal("0.1")}]

    def test_scope_excludes_overflow_outside_the_checks_rows(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0], "in_scope": [False, True]})
        expr = (ir.col("a") + 1).eq(1)
        result = compute(
            runtime,
            table,
            Plan(
                {"valid": ir.count_where(expr)},
                failing_rows={"invalid": ~expr},
                scopes=dict.fromkeys(["valid", "invalid"], ir.col("in_scope")),
            ),
        )
        assert result.values == {"valid": 1}
        assert result.errors == {}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.num_rows == 0


# Plain column names, so every engine's loader can create the table.
EVENTS = pa.table(
    {
        "licence": ["B02-4741962", None, "B02-4807677"],
        "ward": [5, 25, None],
        "active": [True, None, False],
    }
)


class TestSuiteWhere:
    def test_duplicates_are_counted_among_the_selected_rows(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {"sku": ["A", "A", "B", "B"], "status": ["paid", "new", "paid", "paid"]}
        )
        plan = Plan({"duplicated": ir.count_where(ir.is_duplicated(ir.col("sku")))})

        result = compute(runtime, table, plan, ir.col("status").eq("paid"))

        # Across all rows both pairs repeat; among paid rows only B does.
        assert (result.row_count, result.values) == (3, {"duplicated": 2})

    def test_a_scope_applies_within_the_selected_rows(self, runtime: Runtime) -> None:
        plan = Plan(
            metrics={"selected": ROWS, "scoped": ROWS},
            scopes={"scoped": ir.col("ward").ge(10)},
        )

        result = compute(runtime, EVENTS, plan, ir.col("licence").is_null())

        assert result.values == {"selected": 1, "scoped": 1}

    def test_a_row_the_condition_cannot_decide_is_left_out(
        self, runtime: Runtime
    ) -> None:
        result = compute(runtime, EVENTS, Plan({"rows": ROWS}), ir.col("active"))

        # active is [True, None, False]: only the first row is selected.
        assert (result.row_count, result.values) == (1, {"rows": 1})

    def test_failing_rows_come_from_the_selected_rows_only(
        self, runtime: Runtime
    ) -> None:
        missing = ir.col("licence").is_null() | ir.col("ward").is_null()
        plan = Plan(metrics={}, failing_rows={"missing": missing})

        result = compute(runtime, EVENTS, plan, ir.col("active").is_not_null())

        # Rows 1 and 2 miss a value; only rows 0 and 2 are selected.
        failing = result.failing_rows
        assert failing is not None
        assert failing.rows.column("licence").to_pylist() == ["B02-4807677"]

    def test_rows_outside_the_selection_are_never_computed(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [2**63 - 1, 0], "keep": [False, True]})
        expr = (ir.col("a") + 1).eq(1)
        plan = Plan({"valid": ir.count_where(expr)}, failing_rows={"invalid": ~expr})

        result = compute(runtime, table, plan, ir.col("keep"))

        assert (result.values, result.errors) == ({"valid": 1}, {})
        assert result.failing_rows is not None
        assert result.failing_rows.rows.num_rows == 0

    @pytest.mark.parametrize(
        ("where", "message"),
        [
            (ir.col("nope").is_null(), "where=: column 'nope' not found"),
            (ir.col("ward"), "where= expects a boolean, but col('ward') is int64"),
        ],
        ids=["missing-column", "not-boolean"],
    )
    def test_a_condition_that_does_not_fit_the_data_is_a_read_error(
        self, runtime: Runtime, where: ir.Expr, message: str
    ) -> None:
        with pytest.raises(SourceError) as excinfo:
            compute(runtime, EVENTS, Plan({"rows": ROWS}), where)

        assert str(excinfo.value) == message
