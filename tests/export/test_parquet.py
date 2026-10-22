import json
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.exports import LEFT_OUT, MIXED, WITHOUT_COLUMNS
from support.results import STARTED, a_run
from support.rules import MeanAtLeast
from support.s3 import LocalS3
from support.text_report import section

import quollara as qa
from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.export import Parquet

FAILING = FailingRows(
    rows=pa.table({"order_id": [2, 3], "sku": [None, "bad"]}),
    indices={"not_null:sku": pa.array([0]), "matches:sku": pa.array([1])},
)


SNAPSHOT = SnapshotInfo(
    source="https://example.org/orders.zip",
    taken_at=STARTED,
    details={"member": "orders.csv", "encoding": "cp1252"},
)


def provenance(path: Path) -> dict[str, object]:
    metadata = pq.read_schema(path).metadata or {}
    record: dict[str, object] = json.loads(metadata[b"quollara"])
    return record


def orders_suite(dataset: qa.sources.InMemory) -> qa.Suite:
    return qa.Suite(
        "orders",
        dataset=dataset,
        checks=[qa.rules.NotNull("sku"), MeanAtLeast("order_id")],
    )


ORDERS = qa.sources.InMemory({"order_id": [1, 2, 3], "sku": ["A-1", None, None]})


class TestParquet:
    @pytest.mark.parametrize(
        "location", ["failures/orders.csv", "failures/", "failures"], ids=repr
    )
    def test_the_location_ends_in_parquet(self, location: str) -> None:
        with pytest.raises(ValueError, match=r"must end in \.parquet"):
            Parquet(location)

    def test_only_schemes_pyarrow_writes_to_are_accepted(self) -> None:
        with pytest.raises(ValueError, match="cannot write to sftp:// locations"):
            Parquet("sftp://host/failures/orders.parquet")

    def test_a_relative_path_is_recorded_as_absolute(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)

        assert Parquet("failures/orders.parquet").location == str(
            tmp_path / "failures" / "orders.parquet"
        )

    @pytest.mark.parametrize(
        ("location", "shown"),
        [
            ("s3://lake/quality/orders.parquet", "s3://lake/quality/orders.parquet"),
            (
                "s3://key:secret@lake/orders.parquet?region=ca-central-1",
                "s3://key:***@lake/orders.parquet",
            ),
        ],
        ids=["uri", "credentials and options"],
    )
    def test_a_uri_is_recorded_without_secrets_or_options(
        self, location: str, shown: str
    ) -> None:
        assert Parquet(location).location == shown

    def test_with_a_filesystem_the_location_names_its_kind(self, s3: LocalS3) -> None:
        destination = Parquet("lake/orders.parquet", filesystem=s3.filesystem)

        assert destination.location == "s3://lake/orders.parquet"

    def test_the_file_is_the_all_view_with_provenance(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.parquet"

        Parquet(path).receive(a_run("run-1", snapshot=SNAPSHOT), FAILING)

        assert pq.read_table(path).equals(FAILING.combined())
        assert provenance(path) == {
            "schema_version": 1,
            "run_id": "run-1",
            "suite": "orders",
            "dataset": "orders.csv",
            "runtime": "polars",
            "quollara_version": "0.1.0",
            "started_at": "2026-10-19T09:00:00+00:00",
            "snapshot": SNAPSHOT.to_dict(),
            "check_ids": ["not_null:sku", "matches:sku"],
            "failed_checks_column": "failed_checks",
            "left_out": {},
        }

    def test_a_run_without_failing_rows_still_replaces_the_file(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.parquet"
        destination = Parquet(path)
        destination.receive(a_run("run-1"), FAILING)

        destination.receive(a_run("run-2"), FailingRows.none())

        assert pq.read_table(path).num_rows == 0
        assert provenance(path)["run_id"] == "run-2"

    def test_rows_of_a_dataset_without_columns_are_read_back(
        self, tmp_path: Path
    ) -> None:
        destination = Parquet(tmp_path / "orders.parquet")

        destination.receive(a_run("run-1"), WITHOUT_COLUMNS)

        assert destination.for_check("never").num_rows == 2
        assert destination.all().column("failed_checks").to_pylist() == [
            ["never"],
            ["never"],
        ]

    def test_parent_directories_are_created(self, tmp_path: Path) -> None:
        path = tmp_path / "quality" / "2026-10-19" / "orders.parquet"

        Parquet(path).receive(a_run("run-1"), FAILING)

        assert path.exists()

    @pytest.mark.parametrize(
        "failing_step",
        [
            "quollara.export._storage.pq.write_table",
            "quollara.export._storage._replace",
        ],
        ids=["writing", "replacing"],
    )
    def test_a_failed_write_keeps_the_previous_file_whole(
        self, tmp_path: Path, failing_step: str
    ) -> None:
        path = tmp_path / "orders.parquet"
        destination = Parquet(path)
        destination.receive(a_run("run-1"), FAILING)

        with (
            patch(failing_step, autospec=True, side_effect=OSError("disk full")),
            pytest.raises(ExportError, match="disk full"),
        ):
            destination.receive(a_run("run-2"), FailingRows.none())

        assert provenance(path)["run_id"] == "run-1"
        assert pq.read_table(path).num_rows == 2
        assert sorted(p.name for p in tmp_path.iterdir()) == ["orders.parquet"]
        assert destination.run_id == "run-1"

    def test_rows_replaced_by_another_run_are_not_read_back(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.parquet"
        first, second = Parquet(path), Parquet(path)
        first.receive(a_run("run-1"), FAILING)
        second.receive(a_run("run-2"), FAILING)

        with pytest.raises(
            LookupError,
            match="holds the failing rows of run 'run-2', not of run 'run-1'",
        ):
            first.all()

    def test_rows_whose_file_is_gone_are_not_read_back(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.parquet"
        destination = Parquet(path)
        destination.receive(a_run("run-1"), FAILING)
        path.unlink()

        with pytest.raises(LookupError, match=r"^could not read .*orders\.parquet: "):
            destination.all()

    def test_an_s3_uri_uses_the_environments_credentials_and_endpoint(
        self,
        s3: LocalS3,
    ) -> None:
        bucket = s3.new_bucket()
        destination = Parquet(f"s3://{bucket}/failures/orders.parquet")

        destination.receive(a_run("run-1"), FAILING)

        written = pq.read_table(
            f"{bucket}/failures/orders.parquet", filesystem=s3.filesystem
        )
        assert written.equals(FAILING.combined())
        assert destination.location == f"s3://{bucket}/failures/orders.parquet"

    def test_saves_what_parquet_holds_and_records_what_it_left_out(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "licences.parquet"
        destination = Parquet(path)

        left_out = destination.receive(a_run("run-1"), MIXED)

        assert left_out == LEFT_OUT
        written = pq.read_table(path)
        assert written.schema.names == ["licence", "region", "failed_checks"]
        assert written.column("region").type == pa.string()
        assert written.column("region").to_pylist() == ["East", "West"]
        assert provenance(path)["left_out"] == LEFT_OUT
        assert destination.all().column_names == ["licence", "region", "failed_checks"]

    def test_a_run_saves_what_parquet_holds_and_reports_the_rest(
        self, tmp_path: Path
    ) -> None:
        dataset = qa.sources.InMemory(MIXED.rows, name="licences")
        suite = qa.Suite(
            "licences", dataset=dataset, checks=[qa.rules.NotNull("licence")]
        )

        result = qa.run(suite, failing_rows=Parquet(tmp_path / "licences.parquet"))

        assert result.check("not_null:licence").status is qa.Status.FAILED
        assert result.status is qa.Status.FAILED
        assert result.failing_rows is not None
        assert result.failing_rows.left_out == LEFT_OUT
        saved = section(qa.report.to_text(result, width=300), "Failing rows")
        assert saved["Warning"] == (
            "renewal was not saved: Parquet cannot hold month_day_nano_interval"
        )

    def test_a_run_records_the_file_and_the_report_names_it(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.parquet"

        result = qa.run(orders_suite(ORDERS), failing_rows=Parquet(path))

        assert result.failing_rows == qa.FailingRowsResult(str(path), rows=2)
        assert result.check("not_null:sku").exported_rows == 2
        saved = section(qa.report.to_text(result, width=300), "Failing rows")
        assert saved == {"Saved to": str(path), "Rows saved": "2"}

    def test_the_limit_applies_per_check(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.parquet"

        qa.run(orders_suite(ORDERS), failing_rows=Parquet(path, limit=1))

        assert pq.read_table(path).num_rows == 1

    def test_a_missing_bucket_is_the_runs_error(self, s3: LocalS3) -> None:
        destination = Parquet("s3://no-such-bucket/orders.parquet")

        result = qa.run(orders_suite(ORDERS), failing_rows=destination)

        assert result.check("not_null:sku").status is qa.Status.FAILED
        assert result.check("mean_at_least:order_id").status is qa.Status.PASSED
        assert result.status is qa.Status.ERROR
        assert result.failing_rows is not None
        error = result.failing_rows.error
        assert error is not None
        assert error.startswith(
            "could not write failing rows to s3://no-such-bucket/orders.parquet: "
        )
        assert "NO_SUCH_BUCKET" in error
