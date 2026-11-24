import pyarrow as pa
import pytest
from support.sql import SQLiteDataset, SQLiteRuntime

import quollara as qa
from quollara.core import arrow
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import InMemory

WARDS_WITH_A_GAP = InMemory({"Ward": [5, None, 25]}, name="wards")


def run_not_null(dataset: InMemory, failures: qa.FailingRows) -> qa.RunResult:
    suite = qa.Suite("wards", dataset=dataset, checks=[qa.rules.NotNull("Ward")])
    return qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)


class TestFailingRows:
    def test_holds_no_rows_before_a_run(self) -> None:
        failures = qa.FailingRows(limit=2)

        assert failures.run_id is None
        assert failures.check_ids == ()
        with pytest.raises(LookupError, match="pass this view to"):
            failures.all()
        with pytest.raises(LookupError, match="pass this view to"):
            failures.for_check("not_null:Ward")

    def test_says_which_columns_its_rows_leave_out_and_why(self) -> None:
        tags = arrow.unsupported("tags", "int4[]", "postgres column 'tags' is int4[]")
        data = pa.table(
            {"n": [None, 5], "tags": ["{1}", "{2}"]},
            schema=pa.schema([pa.field("n", pa.int64()), tags]),
        )
        suite = qa.Suite(
            "numbers", dataset=SQLiteDataset(data), checks=[qa.rules.NotNull("n")]
        )
        failures = qa.FailingRows()
        assert failures.left_out == {}

        result = qa.run(suite, runtime=SQLiteRuntime(), failing_rows=failures)

        assert result.status is qa.Status.FAILED
        assert failures.all().column_names == ["n", "failed_checks"]
        assert failures.left_out == {"tags": "postgres column 'tags' is int4[]"}

    def test_leaves_out_no_column_quollara_can_read(self) -> None:
        failures = qa.FailingRows()

        run_not_null(WARDS_WITH_A_GAP, failures)

        assert failures.left_out == {}

    def test_negative_limit_is_refused(self) -> None:
        with pytest.raises(ValueError, match="limit must not be negative"):
            qa.FailingRows(limit=-1)

    @pytest.mark.parametrize("limit", [None, 0])
    def test_a_run_without_failing_rows_replaces_earlier_rows(
        self, limit: int | None
    ) -> None:
        failures = qa.FailingRows(limit=limit)
        run_not_null(WARDS_WITH_A_GAP, failures)
        complete = InMemory(pa.table({"Ward": pa.array([5, 25], pa.int64())}))

        result = run_not_null(complete, failures)

        assert failures.run_id == result.run_id
        assert failures.check_ids == ("not_null:Ward",)
        rows = failures.for_check("not_null:Ward")
        assert rows.num_rows == 0
        assert rows.schema == pa.schema([("Ward", pa.int64())])
        assert failures.all().num_rows == 0
