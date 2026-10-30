from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import polars as pl
import pyarrow as pa
import pytest
from support.datasets import CountingDataset, NameOnlyDataset
from support.errors import messages, typed
from support.runtime import compute

from quollara.core import ir, parse
from quollara.core.dataset import Snapshot
from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    SourceError,
    UnsupportedDatasetError,
    cause_of,
    error_type_of,
)
from quollara.core.result import SnapshotInfo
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


UNLOADABLE = [
    pytest.param(
        pa.array([Decimal("1.5"), None], pa.decimal256(76, 38)),
        "it holds decimals in 128 bits, so of up to 38 digits",
        id="wide decimal",
    ),
    pytest.param(
        pa.array([(1, 2, 3), None], pa.month_day_nano_interval()),
        "it has no type for intervals",
        id="interval",
    ),
    pytest.param(
        pa.UnionArray.from_sparse(pa.array([0, 0], pa.int8()), [pa.array([1, None])]),
        "it has no type for unions",
        id="union",
    ),
    pytest.param(
        pa.array([[1], None], pa.list_view(pa.int64())),
        "it has no type for list views",
        id="list view",
    ),
    pytest.param(
        pa.array(
            [{"a": (1, 2, 3)}, None], pa.struct([("a", pa.month_day_nano_interval())])
        ),
        "it has no type for intervals",
        id="interval in a struct",
    ),
    pytest.param(
        pa.array([[Decimal("1")], None], pa.list_(pa.decimal256(20, 0))),
        "it holds decimals in 128 bits, so of up to 38 digits",
        id="decimal256 in a list",
    ),
    pytest.param(
        pa.array([[Decimal("1")], None], pa.list_(pa.decimal256(20, 0), 1)),
        "it holds decimals in 128 bits, so of up to 38 digits",
        id="decimal256 in a fixed-size list",
    ),
    pytest.param(
        pa.array(
            [[("k", (1, 2, 3))], None],
            pa.map_(pa.string(), pa.month_day_nano_interval()),
        ),
        "it has no type for intervals",
        id="interval in a map",
    ),
    pytest.param(
        pa.StructArray.from_arrays(
            [
                pa.RunEndEncodedArray.from_arrays(
                    pa.array([2], pa.int32()),
                    pa.array(["a"]),
                    type=pa.run_end_encoded(pa.int32(), pa.string()),
                )
            ],
            names=["a"],
        ),
        "it decodes run-end encoding only for a whole column",
        id="run-end encoding in a struct",
    ),
]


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
            "PolarsRuntime reads a dataset by taking a snapshot of it, and "
            "NameOnlyDataset has no snapshot()"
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

    def test_an_unexpected_snapshot_failure_on_entering_is_a_source_error(
        self,
    ) -> None:
        class Unreadable:
            name = "orders"

            def snapshot(self) -> Snapshot:
                raise OSError("disk unavailable")

        binding = PolarsRuntime().bind(Unreadable())

        with pytest.raises(SourceError) as excinfo, binding:
            pass

        assert str(excinfo.value) == "Unreadable raised OSError"

    @pytest.mark.parametrize(
        ("where", "kept"),
        [
            (ir.col("s").eq("a"), [1, 3]),
            # Polars would simplify x | ~x to true when filtering on it
            # directly; a missing flag must still leave its row out.
            (ir.col("flag") | ~ir.col("flag"), [1, 2, 3]),
            (ir.lit(True), [1, 2, 3, 4]),
        ],
        ids=["comparison", "missing-values", "no-columns"],
    )
    def test_a_condition_keeps_the_rows_it_selects(
        self, where: ir.Expr, kept: list[int]
    ) -> None:
        table = pa.table(
            {
                "id": [1, 2, 3, 4],
                "s": pa.array(["a", "b", "a", None], pa.large_string()),
                "flag": [True, False, True, None],
            }
        )
        plan = Plan({"rows": ir.row_count()}, failing_rows={"all": ir.lit(True)})

        result = compute(PolarsRuntime(), table, plan, where)

        assert result.row_count == result.values["rows"] == len(kept)
        assert result.failing_rows is not None
        assert result.failing_rows.rows.column("id").to_pylist() == kept
        assert result.failing_rows.rows.schema == table.schema

    @pytest.mark.parametrize(
        ("where", "problem", "error_type"),
        [
            (
                ir.col("day").is_null(),
                "where=: column 'day' not found",
                ErrorType.NOT_FOUND,
            ),
            (
                ir.col("s").matches("(?:a{1000}){1000}"),
                "where=: polars cannot compile pattern '(?:a{1000}){1000}' "
                "(ComputeError)",
                ErrorType.NOT_SUPPORTED,
            ),
            (
                ir.col("span").is_null(),
                "where=: polars cannot load column 'span' "
                "(month_day_nano_interval): it has no type for intervals",
                ErrorType.NOT_SUPPORTED,
            ),
            # Converting this zoned literal to UTC leaves Python's range. Its
            # message quotes the value, so only its class is said.
            (
                ir.col("t").gt(ZONED_YEAR_ONE),
                "where=: polars could not compute the condition (OverflowError)",
                ErrorType.UNKNOWN,
            ),
        ],
        ids=["missing-column", "pattern", "unloadable-column", "untranslatable"],
    )
    def test_a_condition_polars_cannot_apply_is_a_read_error(
        self, where: ir.Expr, problem: str, error_type: ErrorType
    ) -> None:
        table = pa.table(
            {
                "s": ["a", None],
                "span": pa.array([(1, 2, 3), None], pa.month_day_nano_interval()),
                "t": LITERALS.column("t").combine_chunks(),
            }
        )

        with pytest.raises(SourceError) as excinfo:
            compute(PolarsRuntime(), table, Plan({"rows": ir.row_count()}), where)

        assert str(excinfo.value) == problem
        assert error_type_of(excinfo.value) is error_type

    def test_a_row_a_condition_fails_on_is_kept_to_be_counted_as_invalid(
        self,
    ) -> None:
        class Declared:
            name = "orders"

            def snapshot(self) -> Snapshot:
                info = SnapshotInfo(
                    source="orders.csv", taken_at=datetime(2026, 10, 27, tzinfo=UTC)
                )
                days = pa.table({"day": ["2026-10-27", "soon", "2026-10-28"]})
                return Snapshot(days, info, {"day": parse.Declared(pa.date32())})

        on_the_day = ir.col("day").eq(date(2026, 10, 27))

        with PolarsRuntime().bind(Declared(), on_the_day) as execution:
            assert execution.schema == pa.schema({"day": pa.date32()})
            result = execution.compute(Plan({"rows": ir.row_count()}))

        # The day of the second row cannot be read, so it is neither in nor out.
        assert result.row_count == 2
        assert set(execution.invalid_values) == {"day"}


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
        # Why is in Polars's message, which the run logs.
        assert typed(result.errors) == {
            "bad": (
                ErrorType.NOT_SUPPORTED,
                "polars cannot compile pattern '(?:a{1000}){1000}' (ComputeError)",
            )
        }
        assert "size limit" in str(result.errors["bad"].__cause__)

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
        assert typed(result.errors) == {"bad": (ErrorType.NOT_SUPPORTED, message)}

    @pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
    def test_a_literal_polars_cannot_hold_is_an_error_for_that_condition(
        self, condition: ir.Expr, message: str
    ) -> None:
        plan = Plan(
            metrics={"rows": ir.row_count()},
            failing_rows={"bad": condition, "missing": ir.col("n").is_null()},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert messages(result.errors) == {"bad": message}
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
        assert typed(result.errors) == {
            "scoped": (ErrorType.NOT_SUPPORTED, f"where=: {message}")
        }

    def test_a_value_polars_cannot_translate_is_an_error_for_its_key_only(self) -> None:
        # Converting this zoned literal to UTC leaves Python's range of dates.
        early = ir.col("t").gt(ZONED_YEAR_ONE)
        plan = Plan(
            metrics={"bad": ir.count_where(early), "scoped": ir.row_count()},
            failing_rows={"bad_rows": early, "missing": ir.col("n").is_null()},
            scopes={"scoped": early},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        # Python's message can quote the value, so only its class is said.
        message = "polars could not translate the expression (OverflowError)"
        assert messages(result.errors) == {
            "bad": message,
            "bad_rows": message,
            "scoped": f"where=: {message}",
        }
        assert {cause_of(error) for error in result.errors.values()} == {
            "OverflowError"
        }
        assert result.failing_rows is not None
        assert result.failing_rows.check_ids == ("missing",)

    def test_an_expression_polars_rejects_after_the_type_rules_is_an_internal_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A defect in translation stands in for one in the type rules or the
        # translation; no rule a user writes reaches it.
        def mistranslated(
            node: ir.Node, schema: pa.Schema, invalid: object = None
        ) -> pl.Expr:
            return pl.col("absent").sum()

        monkeypatch.setattr(_runtime, "translate", mistranslated)
        plan = Plan(
            metrics={"rows": ir.row_count()},
            failing_rows={"missing": ir.col("n").is_null()},
        )

        result = compute(PolarsRuntime(), LITERALS, plan)

        assert typed(result.errors) == {
            "rows": (
                ErrorType.UNKNOWN,
                "internal error: polars rejected a type-checked expression "
                "(ColumnNotFoundError)",
            )
        }
        assert result.failing_rows is not None
        assert result.failing_rows.check_ids == ("missing",)

    def test_a_computation_polars_fails_is_said_by_its_class_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A cast that fails on a value stands in for any computation Polars
        # fails with the data in its message.
        def failing(
            node: ir.Node, schema: pa.Schema, invalid: object = None
        ) -> pl.Expr:
            return pl.col("n").cast(pl.UInt8, strict=True).sum()

        monkeypatch.setattr(_runtime, "translate", failing)
        table = pa.table({"n": [300, 1]})

        plan = Plan(metrics={"bad": ir.count(ir.col("n"))})

        result = compute(PolarsRuntime(), table, plan)

        assert typed(result.errors) == {
            "bad": (
                ErrorType.UNKNOWN,
                "polars could not compute expression (InvalidOperationError)",
            )
        }
        assert "300" in str(result.errors["bad"].__cause__)

    @pytest.mark.parametrize(("column", "reason"), UNLOADABLE)
    def test_a_column_polars_cannot_load_is_an_error_only_for_what_reads_it(
        self, column: "pa.Array[Any]", reason: str
    ) -> None:
        table = pa.table({"n": [1, None], "x": column})
        plan = Plan(
            metrics={
                "rows": ir.row_count(),
                "missing_n": ir.count_where(ir.col("n").is_null()),
                "missing_x": ir.count_where(ir.col("x").is_null()),
            },
            failing_rows={"n_rows": ir.col("n").is_null()},
        )

        result = compute(PolarsRuntime(), table, plan)

        assert result.values == {"rows": 2, "missing_n": 1}
        assert typed(result.errors) == {
            "missing_x": (
                ErrorType.NOT_SUPPORTED,
                f"polars cannot load column 'x' ({column.type}): {reason}",
            )
        }
        # A failing row keeps every column, the one Polars cannot load too.
        assert result.failing_rows is not None
        assert result.failing_rows.rows.schema == table.schema
        assert result.failing_rows.rows.num_rows == 1

    def test_columns_are_loaded_exactly_in_a_form_polars_holds(self) -> None:
        india = timezone(timedelta(hours=5, minutes=30))
        table = pa.table(
            {
                "amount": pa.array(
                    [Decimal("1.50"), Decimal("2.25"), None], pa.decimal256(20, 2)
                ),
                "region": pa.RunEndEncodedArray.from_arrays(
                    pa.array([2, 3], pa.int32()),
                    pa.array(["East", None]),
                    type=pa.run_end_encoded(pa.int32(), pa.string()),
                ),
                "seen": pa.array(
                    [datetime(2026, 10, 21, 9, tzinfo=india), None, None],
                    pa.timestamp("us", "+05:30"),
                ),
            }
        )
        east = ir.col("region").eq("East")
        plan = Plan(
            metrics={
                "over_2": ir.count_where(ir.col("amount").gt(Decimal("2"))),
                "east": ir.count_where(east),
                # 09:00 at +05:30 is 03:30 in UTC.
                "before_4_utc": ir.count_where(
                    ir.col("seen").lt(datetime(2026, 10, 21, 4, tzinfo=UTC))
                ),
            },
            failing_rows={"east_rows": east},
        )

        result = compute(PolarsRuntime(), table, plan)

        assert result.errors == {}
        assert result.values == {"over_2": 1, "east": 2, "before_4_utc": 1}
        assert result.failing_rows is not None
        assert result.failing_rows.rows.schema == table.schema

    def test_columns_no_key_reads_are_not_loaded(self) -> None:
        # Two columns with one name cannot be loaded, but nothing reads them.
        table = pa.Table.from_arrays(
            [pa.array([1, None]), pa.array(["a", "b"]), pa.array(["c", "d"])],
            names=["n", "notes", "notes"],
        )

        result = compute(
            PolarsRuntime(),
            table,
            Plan({"missing": ir.count_where(ir.col("n").is_null())}),
        )

        assert (result.values, result.errors) == ({"missing": 1}, {})

    def test_a_polars_panic_is_an_execution_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Stands in for a panic inside Polars, which no known input causes.
        def panicking(table: pa.Table, plan: Plan, declared: object) -> None:
            raise pl.exceptions.PanicException("index out of bounds")

        monkeypatch.setattr(_runtime, "_compute", panicking)

        with pytest.raises(ExecutionError, match=r"^polars failed \(PanicException\)$"):
            compute(
                PolarsRuntime(), pa.table({"n": [1]}), Plan({"rows": ir.row_count()})
            )
