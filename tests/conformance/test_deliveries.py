"""A table partition decided the same on every runtime, through a whole run."""

from datetime import date

import pyarrow as pa
import pytest
from support.runtime import compute

import quollara as qa
from quollara.core import ir
from quollara.core.runtime import Plan, Runtime
from quollara.rules import Between
from quollara.sources import InMemory

TRADES = pa.table(
    {
        "file_date": pa.array(
            [date(2026, 11, 11), date(2026, 11, 12), date(2026, 11, 12)], pa.date32()
        ),
        "quantity": pa.array([-1, 5, 7], pa.int64()),
    }
)


class TestTablePartition:
    @pytest.mark.parametrize(
        ("day", "rows"), [(date(2026, 11, 12), 2), (date(2026, 11, 13), 0)]
    )
    def test_an_empty_plan_counts_the_partitions_rows(
        self, runtime: Runtime, day: date, rows: int
    ) -> None:
        # A delivery is counted before its checks, with a plan of no metrics.
        result = compute(runtime, TRADES, Plan({}), ir.col("file_date").eq(day))

        assert (result.row_count, result.values, result.errors) == (rows, {}, {})

    @pytest.mark.parametrize(
        ("day", "status", "rows"),
        [
            (date(2026, 11, 12), qa.Status.PASSED, 2),
            (date(2026, 11, 13), qa.Status.FAILED, 0),
        ],
    )
    def test_a_run_checks_only_the_partition_or_finds_it_not_there(
        self, runtime: Runtime, day: date, status: qa.Status, rows: int
    ) -> None:
        suite = qa.Suite(
            "trades",
            dataset=InMemory(TRADES, name="trades"),
            delivery=qa.Delivery(
                availability=qa.delivery.TablePartition(file_date=day)
            ),
            checks=[Between("quantity", 0, None)],
        )

        result = qa.run(suite, runtime=runtime)

        assert result.error is None
        assert (result.status, result.row_count) == (status, rows)
        assert result.delivery is not None
        assert result.delivery.availability.status is (
            qa.Status.PASSED if rows else qa.Status.FAILED
        )
