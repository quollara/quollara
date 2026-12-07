import sqlite3
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from support.datasets import CountingDataset
from support.errors import messages, typed
from support.sql import SQLITE, SQLiteDataset, SQLiteRelation, SQLiteRuntime

import quollara as qa
from quollara.core import arrow, ir
from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    SourceError,
    UnsupportedDatasetError,
    engine_code_of,
)
from quollara.core.runtime import ComputeResult, InvalidValues, Plan
from quollara.core.sql import SqlInvalidValues, SqlQuery, SqlQueryError
from quollara.runtimes._sql.execution import bind

OVERFLOW = (ErrorType.INVALID_DATA, "add result does not fit signed Int64")
REJECTED = "sqlite rejected query: no such function: REGEXP"


def numbers() -> pa.Table:
    return pa.table({"n": [1, 2, 3, None], "s": ["a", "b", "a", None]})


class _TrailingZerosDropped(SQLiteRelation):
    """Stores decimals as floats, and gives them back without trailing zeros."""

    @staticmethod
    def _stored(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)
        return SQLiteRelation._stored(value)

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        return [
            {
                name: Decimal(repr(value)).normalize()
                if isinstance(value, float)
                else value
                for name, value in row.items()
            }
            for row in super().query(query)
        ]


def computed(dataset: SQLiteDataset, plan: Plan) -> ComputeResult:
    with bind(SQLITE, dataset) as execution:
        return execution.compute(plan)


class TestBind:
    def test_refuses_other_datasets_before_reading(self) -> None:
        dataset = CountingDataset({"n": [1]})
        with pytest.raises(UnsupportedDatasetError) as excinfo:
            bind(SQLITE, dataset)
        assert str(excinfo.value) == (
            "the SQLite runtime reads only native SQLite SQL relations, and "
            "CountingDataset offers none"
        )
        assert excinfo.value.helps == "Load it into SQLite."
        assert dataset.snapshots == 0
        other = SQLiteDataset(numbers())
        other.dialect = "trino"
        with pytest.raises(UnsupportedDatasetError, match="SQLiteDataset offers trino"):
            bind(SQLITE, other)

    def test_holds_the_read_only_inside_the_binding(self) -> None:
        dataset = SQLiteDataset(numbers())
        binding = bind(SQLITE, dataset)
        assert dataset.relation.held is False
        with binding as execution:
            assert dataset.relation.held is True
            result = execution.compute(Plan({"rows": ir.row_count()}))
        assert dataset.relation.held is False
        assert result.values == {"rows": 4}

    def test_the_source_holds_only_the_rows_the_condition_selects(self) -> None:
        dataset = SQLiteDataset(numbers())
        plan = Plan(
            {"counted": ir.count(ir.col("n"))},
            failing_rows={"big": ir.col("n").gt(1)},
        )

        with bind(SQLITE, dataset, ir.col("s").eq("a")) as execution:
            result = execution.compute(plan)
            assert result.failing_rows is not None
            rows = result.failing_rows.materialize()

        assert dataset.condition is not None
        assert [p.name for p in dataset.condition.parameters] == ["w0"]
        assert (result.row_count, result.values) == (2, {"counted": 2})
        assert rows.rows.to_pydict() == {"n": [3], "s": ["a"]}

    @pytest.mark.parametrize(
        ("dtype", "low", "high"),
        [
            (pa.decimal128(10, 2), "-5.00", "25.00"),
            # 38 digits, beyond Python's default precision of 28.
            (
                pa.decimal128(38, 36),
                "-5.000000000000000000000000000000000000",
                "25.000000000000000000000000000000000000",
            ),
        ],
        ids=["10-2", "38-36"],
    )
    def test_a_decimal_minimum_and_maximum_keep_the_scale_of_their_type(
        self, dtype: pa.DataType, low: str, high: str
    ) -> None:
        # As BigQuery's NUMERIC: the engine drops a decimal's trailing zeros.
        dataset = SQLiteDataset(pa.table({"unused": [1]}))
        amounts = pa.table(
            {"amount": pa.array([Decimal("25"), Decimal("-5"), None], dtype)}
        )
        dataset.relation = _TrailingZerosDropped(amounts)
        plan = Plan(
            {
                "low": ir.minimum(ir.col("amount")),
                "high": ir.maximum(ir.col("amount")),
            }
        )

        values = computed(dataset, plan).values

        assert {key: str(value) for key, value in values.items()} == {
            "low": low,
            "high": high,
        }

    def test_without_a_condition_the_source_is_given_none(self) -> None:
        dataset = SQLiteDataset(numbers())

        assert computed(dataset, Plan({"rows": ir.row_count()})).row_count == 4
        assert dataset.condition is None

    @pytest.mark.parametrize(
        ("where", "problem"),
        [
            (ir.col("day").is_null(), "where=: column 'day' not found"),
            (ir.col("n").between(1, 2), "where=: test dialect cannot lower this node"),
        ],
        ids=["missing-column", "not-lowered"],
    )
    def test_a_condition_the_source_cannot_apply_is_a_read_error(
        self, where: ir.Expr, problem: str
    ) -> None:
        dataset = SQLiteDataset(numbers())

        with pytest.raises(SourceError) as excinfo, bind(SQLITE, dataset, where):
            pass

        assert str(excinfo.value) == problem

    def test_a_value_the_source_says_is_invalid_fails_on_its_row(self) -> None:
        dataset = SQLiteDataset(numbers())
        dataset.relation.invalid_values = {
            # Never null: a missing value is not invalid.
            "s": SqlInvalidValues(
                '("s" IS NOT NULL AND "s" = \'b\')', InvalidValues("valid text")
            )
        }
        plan = Plan(
            {
                "invalid": ir.count_where(ir.fails(ir.col("s"))),
                "rows": ir.row_count(),
                "values": ir.count(ir.col("s")),
            },
            scopes={"values": ~ir.fails(ir.col("s"))},
        )

        with bind(SQLITE, dataset) as execution:
            result = execution.compute(plan)

        assert execution.invalid_values == {"s": InvalidValues("valid text")}
        assert result.values == {"invalid": 1, "rows": 4, "values": 2}

    def test_takes_one_query_whatever_the_scopes(self) -> None:
        dataset = SQLiteDataset(numbers())
        a, big = ir.col("s").eq("a"), ir.col("n").gt(1)
        plan = Plan(
            {
                "rows": ir.row_count(),
                "missing": ir.count_where(ir.col("n").is_null()),
                "a rows": ir.row_count(),
                "a counted": ir.count(ir.col("n")),
                "big rows": ir.row_count(),
            },
            failing_rows={"not a": ~a, "big not a": ~a},
            scopes={"a rows": a, "a counted": a, "big rows": big, "big not a": big},
        )

        result = computed(dataset, plan)

        assert result.errors == {}
        assert result.row_count == 4
        assert result.values == {
            "rows": 4,
            "missing": 1,
            "a rows": 2,
            "a counted": 2,
            "big rows": 2,
        }
        assert result.failing_rows is not None
        assert result.failing_rows.counts == {"not a": 1, "big not a": 1}
        assert len(dataset.relation.queries) == 1

    def test_a_rejected_metric_is_found_by_halving_the_query(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        dataset = SQLiteDataset(numbers())
        metrics: dict[str, ir.Agg] = {
            f"is {i}": ir.count_where(ir.col("n").eq(i)) for i in range(62)
        }
        metrics["regex"] = ir.count_where(ir.col("s").matches("a"))

        result = computed(dataset, Plan(metrics))

        assert messages(result.errors) == {"regex": REJECTED}
        assert result.values == {
            f"is {i}": 1 if i in (1, 2, 3) else 0 for i in range(62)
        }
        # 64 metrics with the row count: the whole query, then both halves of
        # the rejected half at each of six levels. One query per key is 65.
        assert len(dataset.relation.queries) == 13
        # The key's error is the engine's rejection itself, with its code and
        # the engine's own error, which the run logs with the check.
        rejected = result.errors["regex"]
        assert isinstance(rejected, SqlQueryError)
        assert engine_code_of(rejected) == "SQLITE_ERROR"
        assert isinstance(rejected.__cause__, sqlite3.OperationalError)
        assert caplog.records == []

    def test_a_row_its_scope_fails_on_is_left_out_of_its_keys(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [2**63 - 1, 0]}))
        overflow = (ir.col("n") + 1).gt(0)
        plan = Plan(
            {"scoped": ir.row_count(), "whole": ir.row_count()},
            scopes={"scoped": overflow},
        )

        result = computed(dataset, plan)

        assert result.values == {"scoped": 1, "whole": 2}
        assert result.errors == {}
        assert len(dataset.relation.queries) == 1

    def test_a_scope_the_engine_rejects_is_the_error_of_its_keys(self) -> None:
        dataset = SQLiteDataset(numbers())
        plan = Plan(
            {"scoped": ir.row_count(), "whole": ir.row_count()},
            scopes={"scoped": ir.col("s").matches("a")},
        )

        result = computed(dataset, plan)

        assert result.values == {"whole": 4}
        assert messages(result.errors) == {"scoped": f"where=: {REJECTED}"}
        assert engine_code_of(result.errors["scoped"]) == "SQLITE_ERROR"

    def test_an_error_in_any_row_is_the_error_of_its_metric(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [2**63 - 1, 0]}))
        plan = Plan(
            {"bad": ir.count_where((ir.col("n") + 1).gt(0)), "rows": ir.row_count()}
        )

        result = computed(dataset, plan)

        assert result.values == {"rows": 2}
        assert typed(result.errors) == {"bad": OVERFLOW}

    def test_an_error_inside_list_elements_names_its_cause(self) -> None:
        dtype = pa.list_(pa.list_(pa.int64()))
        dataset = SQLiteDataset(pa.table({"x": pa.array([[[2**62]]], dtype)}))
        predicate = ir.col("x").list_any(
            lambda outer: outer.list_all(lambda inner: (inner + inner).gt(0))
        )
        plan = Plan({"bad": ir.count_where(predicate), "rows": ir.row_count()})

        result = computed(dataset, plan)

        assert result.values == {"rows": 1}
        assert typed(result.errors) == {"bad": OVERFLOW}

    def test_a_node_the_dialect_cannot_lower_is_the_error_of_its_key(self) -> None:
        dataset = SQLiteDataset(numbers())
        plan = Plan({"mean": ir.mean(ir.col("n")), "rows": ir.row_count()})

        result = computed(dataset, plan)

        assert result.values == {"rows": 4}
        assert typed(result.errors) == {
            "mean": (ErrorType.NOT_SUPPORTED, "test dialect cannot aggregate this node")
        }

    def test_a_table_the_engine_cannot_read_fails_the_computation(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        dataset = SQLiteDataset(numbers())
        dataset.relation.connection.execute("DROP TABLE data")
        with pytest.raises(SqlQueryError, match="no such table") as excinfo:
            computed(dataset, Plan({"rows": ir.row_count()}))
        # The engine's error stays the cause, for its code; the run logs it.
        assert isinstance(excinfo.value.__cause__, sqlite3.OperationalError)
        assert caplog.records == []

    def test_failing_rows_wait_for_transfer_and_come_once_each(self) -> None:
        dataset = SQLiteDataset(numbers())
        n, s = ir.col("n"), ir.col("s")
        plan = Plan(
            {},
            failing_rows={"small": n.lt(3), "a": s.eq("a"), "big b": s.eq("b")},
            failing_rows_limit=1,
            scopes={"big b": n.gt(1)},
        )
        with bind(SQLITE, dataset) as execution:
            result = execution.compute(plan)
            computing = len(dataset.relation.queries)
            assert result.failing_rows is not None
            assert result.failing_rows.counts == {"small": 1, "a": 1, "big b": 1}
            rows = result.failing_rows.materialize()

        assert len(dataset.relation.queries) == computing + 1
        # The first small and first a row is row 0; the first b row of the
        # big rows is row 1.
        assert rows.rows.to_pylist() == [{"n": 1, "s": "a"}, {"n": 2, "s": "b"}]
        assert rows.rows.schema == numbers().schema
        assert {key: v.to_pylist() for key, v in rows.indices.items()} == {
            "small": [0],
            "a": [0],
            "big b": [1],
        }

    def test_failing_rows_leave_out_a_column_quollara_cannot_read_and_say_why(
        self,
    ) -> None:
        tags = arrow.unsupported("tags", "int4[]", "postgres column 'tags' is int4[]")
        data = pa.table(
            {"n": [1, 5], "tags": ["{1}", "{2}"]},
            schema=pa.schema([pa.field("n", pa.int64()), tags]),
        )
        plan = Plan({}, failing_rows={"small": ir.col("n").lt(3)})
        with bind(SQLITE, SQLiteDataset(data)) as execution:
            result = execution.compute(plan)
            assert result.failing_rows is not None
            rows = result.failing_rows.materialize()

        assert rows.rows.to_pylist() == [{"n": 1}]
        assert rows.left_out == {"tags": "postgres column 'tags' is int4[]"}

    def test_a_limit_of_zero_transfers_nothing(self) -> None:
        dataset = SQLiteDataset(numbers())
        plan = Plan({}, failing_rows={"a": ir.col("s").eq("a")}, failing_rows_limit=0)
        with bind(SQLITE, dataset) as execution:
            result = execution.compute(plan)
            computing = len(dataset.relation.queries)
            assert result.failing_rows is not None
            rows = result.failing_rows.materialize()

        assert len(dataset.relation.queries) == computing
        assert rows.rows.num_rows == 0
        assert rows.rows.schema == numbers().schema
        assert {key: v.to_pylist() for key, v in rows.indices.items()} == {"a": []}

    def test_failing_rows_are_not_transferred_after_the_binding(self) -> None:
        result = computed(
            SQLiteDataset(numbers()),
            Plan({}, failing_rows={"a": ir.col("s").eq("a")}),
        )
        assert result.failing_rows is not None
        with pytest.raises(ExecutionError, match="SQLite read has been released"):
            result.failing_rows.materialize()

    def test_transfer_failures_keep_only_safe_messages(self) -> None:
        dataset = SQLiteDataset(numbers())
        plan = Plan({}, failing_rows={"a": ir.col("s").eq("a")})
        with bind(SQLITE, dataset) as execution:
            pending = execution.compute(plan).failing_rows
            assert pending is not None
            dataset.relation.connection.execute("DROP TABLE data")
            with pytest.raises(ExecutionError, match="them: sqlite rejected query: no"):
                pending.materialize()

        # Arrow quotes the value it cannot convert, which can be the user's.
        dataset = SQLiteDataset(numbers())
        dataset.relation.connection.execute("UPDATE data SET n = 'secret'")
        with bind(SQLITE, dataset) as execution:
            pending = execution.compute(plan).failing_rows
            assert pending is not None
            with pytest.raises(ExecutionError) as raised:
                pending.materialize()
        message = str(raised.value)
        assert message == "SQLite could not send them (ArrowInvalid)"

    def test_a_failed_release_keeps_the_completed_results(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [1, 2]}))
        dataset.release_error = ExecutionError("could not end the read")
        suite = qa.Suite("s", dataset=dataset, checks=[qa.rules.NotNull("n")])

        result = qa.run(suite, runtime=SQLiteRuntime())

        assert result.status is qa.Status.ERROR
        assert result.checks[0].status is qa.Status.PASSED
        assert result.error is not None
        assert result.error.step is qa.Step.CLEAN_UP
        assert result.error.message == (
            "Could not clean up after the checks: could not end the read. The "
            "checks' results are kept."
        )

    def test_a_failed_service_fails_the_run(self) -> None:
        dataset = SQLiteDataset(numbers())
        dataset.relation.connection.close()
        suite = qa.Suite("s", dataset=dataset, checks=[qa.rules.NotNull("n")])

        result = qa.run(suite, runtime=SQLiteRuntime())

        assert result.checks[0].status is qa.Status.NOT_RUN
        assert result.error is not None
        assert result.error.step is qa.Step.COMPUTE
        assert result.error.message.startswith(
            "Could not compute the checks: sqlite failed: Cannot operate on a closed"
        )
