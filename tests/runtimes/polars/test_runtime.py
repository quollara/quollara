from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import polars as pl
import pyarrow as pa
import pytest
from support.datasets import CountingDataset, NameOnlyDataset
from support.runtime import compute

from quollara.core import ir
from quollara.core.dataset import Snapshot
from quollara.core.errors import ExecutionError, SourceError, UnsupportedDatasetError
from quollara.core.runtime import Plan
from quollara.runtimes.polars import PolarsRuntime, _runtime

ZONED_YEAR_ONE = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5)))


LITERALS = pa.table(
    {
        "n": [1, None],
        "d": pa.array([Decimal("1.00"), None], pa.decimal128(10, 2)),
        "t": pa.array(
            [datetime(2026, 10, 21, tzinfo=UTC), None], pa.timestamp("us", "UTC")
        ),
    }
)


BEYOND_LIMITS = [
    pytest.param(
        ir.col("n").lt(2**127),
        "polars cannot represent the literal 170141183460469231731687303715884105728: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_above",
    ),
    pytest.param(
        ir.col("n").gt(-(2**127) - 1),
        "polars cannot represent the literal -170141183460469231731687303715884105729: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_below",
    ),
    pytest.param(
        ir.col("n").is_in([1, 2**130]),
        "polars cannot represent the literal 1361129467683753853853498429727072845824: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_in_set",
    ),
    pytest.param(
        ir.col("d").lt(Decimal("1" * 39)),
        f"polars cannot represent the literal {'1' * 39}: "
        "decimals must have at most 38 digits",
        id="39_digits",
    ),
    pytest.param(
        ir.col("d").lt(Decimal("1E+38")),
        "polars cannot represent the literal 1E+38: "
        "decimals must have at most 38 digits",
        id="39_digits_exponent",
    ),
    pytest.param(
        # Polars translates this one, then panics when computing it.
        ir.col("d").gt(Decimal("1E-39")),
        "polars cannot represent the literal 1E-39: "
        "decimals must have at most 38 digits",
        id="scale_39",
    ),
]


class TestPolarsRuntime:
    def test_name_is_polars(self) -> None:
        assert PolarsRuntime().name == "polars"

    def test_bind_refuses_a_dataset_that_takes_no_snapshot(self) -> None:
        with pytest.raises(UnsupportedDatasetError) as excinfo:
            PolarsRuntime().bind(NameOnlyDataset())

        assert str(excinfo.value) == (
            "polars cannot read dataset 'orders': it reads a dataset by taking a "
            "snapshot of it, and NameOnlyDataset has no snapshot()"
        )

    def test_bind_reads_nothing_until_its_context_is_entered(self) -> None:
        dataset = CountingDataset({"Ward": [5, None]})

        binding = PolarsRuntime().bind(dataset)
        assert dataset.snapshots == 0
        with binding as execution:
            assert dataset.snapshots == 1
            result = execution.compute(Plan(metrics={"rows": ir.row_count()}))

        assert result.values == {"rows": 2}
        assert execution.snapshot.source == "in-memory dict"
        assert dataset.snapshots == 1

    def test_a_snapshot_that_fails_on_entering_names_the_dataset(self) -> None:
        class Unreadable:
            name = "orders"

            def snapshot(self) -> Snapshot:
                raise OSError("disk unavailable")

        binding = PolarsRuntime().bind(Unreadable())

        with pytest.raises(SourceError) as excinfo, binding:
            pass

        assert str(excinfo.value) == "could not read dataset 'orders': disk unavailable"


class TestCompute:
    def test_pattern_the_engine_rejects_is_an_error_for_that_metric(self) -> None:
        table = pa.table({"p": ["aaa", None]})
        plan = Plan(
            metrics={
                # Portable, but larger than Polars' compiled-pattern size limit.
                "bad": ir.count_where(ir.col("p").matches("(?:a{1000}){1000}")),
                "rows": ir.row_count(),
            }
        )

        result = compute(PolarsRuntime(), table, plan)

        assert result.values == {"rows": 2}
        assert result.errors["bad"].startswith(
            "polars cannot compile pattern '(?:a{1000}){1000}': "
        )

    @pytest.mark.parametrize(
        ("condition", "expected"),
        [
            (ir.col("n").lt(2**127 - 1), 1),
            (ir.col("n").gt(-(2**127)), 1),
            (ir.col("d").lt(Decimal("1" * 38)), 1),
            (ir.col("d").lt(Decimal("1.5E+37")), 1),
            (ir.col("d").gt(Decimal("1E-38")), 1),
            (ir.col("d").lt(Decimal("0." + "1" * 38)), 0),
        ],
        ids=[
            "int_max",
            "int_min",
            "38_digits",
            "38_digits_exponent",
            "scale_38",
            "fraction_38",
        ],
    )
    def test_a_literal_at_polars_limits_is_computed(
        self, condition: ir.Expr, expected: int
    ) -> None:
        plan = Plan(metrics={"fits": ir.count_where(condition)})

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert result.errors == {}
        assert result.values == {"fits": expected}

    @pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
    def test_a_literal_polars_cannot_hold_is_an_error_for_that_metric(
        self, condition: ir.Expr, message: str
    ) -> None:
        plan = Plan(metrics={"bad": ir.count_where(condition), "rows": ir.row_count()})

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert result.values == {"rows": 2}
        assert result.errors == {"bad": message}

    @pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
    def test_a_literal_polars_cannot_hold_is_an_error_for_that_condition(
        self, condition: ir.Expr, message: str
    ) -> None:
        plan = Plan(
            metrics={"rows": ir.row_count()},
            failing_rows={"bad": condition, "missing": ir.col("n").is_null()},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert result.errors == {"bad": message}
        assert result.failing_rows is not None
        assert result.failing_rows.for_check("missing").column("n").to_pylist() == [
            None
        ]

    @pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
    def test_a_literal_polars_cannot_hold_in_where_is_an_error_for_what_it_limits(
        self, condition: ir.Expr, message: str
    ) -> None:
        plan = Plan(
            metrics={"scoped": ir.row_count(), "rows": ir.row_count()},
            scopes={"scoped": condition},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert result.values == {"rows": 2}
        assert result.errors == {"scoped": f"where=: {message}"}

    def test_a_value_polars_cannot_translate_is_an_error_for_its_key_only(self) -> None:
        # Converting this zoned literal to UTC leaves Python's range of dates.
        early = ir.col("t").gt(ZONED_YEAR_ONE)
        plan = Plan(
            metrics={"bad": ir.count_where(early), "scoped": ir.row_count()},
            failing_rows={"bad_rows": early, "missing": ir.col("n").is_null()},
            scopes={"scoped": early},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        message = (
            "polars could not translate the expression: "
            "OverflowError: date value out of range"
        )
        assert result.errors == {
            "bad": message,
            "bad_rows": message,
            "scoped": f"where=: {message}",
        }
        assert result.failing_rows is not None
        assert result.failing_rows.check_ids == ("missing",)

    def test_an_expression_polars_rejects_after_the_type_rules_is_an_internal_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A defect in translation stands in for one in the type rules or the
        # translation; no rule a user writes reaches it.
        def mistranslated(node: ir.Node, schema: pa.Schema) -> pl.Expr:
            return pl.col("absent").sum()

        monkeypatch.setattr(_runtime, "to_polars", mistranslated)
        plan = Plan(
            metrics={"rows": ir.row_count()},
            failing_rows={"missing": ir.col("n").is_null()},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert list(result.errors) == ["rows"]
        assert result.errors["rows"].startswith(
            "internal error: polars rejected a type-checked expression: "
        )
        assert result.failing_rows is not None
        assert result.failing_rows.check_ids == ("missing",)

    def test_data_polars_cannot_load_fails_the_computation(self) -> None:
        interval = pa.array([pa.scalar((1, 2, 3), pa.month_day_nano_interval())])
        table = pa.table({"n": [1], "gap": interval})

        with pytest.raises(ExecutionError, match=r"^polars could not load the data: "):
            compute(PolarsRuntime(), table, Plan({"rows": ir.row_count()}))
