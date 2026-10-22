import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest
from support.exports import LEFT_OUT, MIXED, WITHOUT_COLUMNS
from support.results import a_run
from support.s3 import LocalS3
from support.text_report import section

import quollara as qa
from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.export import ParquetDataset
from quollara.export.parquet_dataset import PartitionKey

FAILING = FailingRows(
    rows=pa.table({"order_id": [2, 3], "sku": [None, "bad"]}),
    indices={"not_null:sku": pa.array([0]), "matches:sku": pa.array([1])},
)


def files_under(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


class TestParquetDataset:
    @pytest.mark.parametrize(
        "keys",
        [("run_id",), ("run_date", "run_date"), ("region",)],
        ids=["run_id is always last", "repeated", "unknown"],
    )
    def test_partition_keys_are_distinct_run_level_facts(
        self, keys: Sequence[str]
    ) -> None:
        with pytest.raises(ValueError, match="partition_by must list distinct keys"):
            ParquetDataset("failures/", partition_by=keys)  # type: ignore[arg-type]

    def test_a_dataset_location_is_not_a_file(self) -> None:
        with pytest.raises(ValueError, match=r"names a file.*use qa\.export\.Parquet"):
            ParquetDataset("failures/orders.parquet")

    def test_max_rows_per_file_is_positive(self) -> None:
        with pytest.raises(ValueError, match="must be positive"):
            ParquetDataset("failures/", max_rows_per_file=0)

    @pytest.mark.parametrize(
        ("partition_by", "directory"),
        [
            (("run_date",), "run_date=2026-10-19/run_id=run-1"),
            ((), "run_id=run-1"),
            (
                ("suite", "dataset", "run_date"),
                "suite=orders/dataset=orders.csv/run_date=2026-10-19/run_id=run-1",
            ),
        ],
        ids=["default", "run alone", "suite and dataset"],
    )
    def test_each_run_writes_its_own_directory(
        self, tmp_path: Path, partition_by: Sequence[PartitionKey], directory: str
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=partition_by)

        destination.receive(a_run("run-1"), FAILING)

        assert files_under(tmp_path) == [
            "_quollara_dataset.json",
            f"{directory}/_manifest.json",
            f"{directory}/part-0.parquet",
        ]
        assert destination.location == f"{tmp_path}/{directory}"

    def test_partition_values_are_uri_encoded(self, tmp_path: Path) -> None:
        run = a_run("run 1")
        destination = ParquetDataset(tmp_path, partition_by=("suite",))

        destination.receive(run, FAILING)

        assert (
            tmp_path / "suite=orders" / "run_id=run%201" / "_manifest.json"
        ).exists()

    def test_earlier_runs_are_never_touched(self, tmp_path: Path) -> None:
        destination = ParquetDataset(tmp_path)
        destination.receive(a_run("run-1"), FAILING)

        destination.receive(a_run("run-2"), FailingRows.none())

        assert {p.parent.name for p in tmp_path.rglob("part-0.parquet")} == {
            "run_id=run-1",
            "run_id=run-2",
        }
        root = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
        assert root.column("run_id").to_pylist() == ["run-1", "run-1"]
        assert set(root.column_names) >= {
            "order_id",
            "failed_checks",
            "run_date",
            "run_id",
        }

    def test_a_run_without_failing_rows_writes_an_empty_part(
        self, tmp_path: Path
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=())

        destination.receive(a_run("run-1"), FailingRows.none())

        part = pq.read_table(tmp_path / "run_id=run-1" / "part-0.parquet")
        assert part.num_rows == 0
        assert part.column_names == ["failed_checks"]

    def test_rows_of_a_dataset_without_columns_are_read_back(
        self, tmp_path: Path
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=())

        destination.receive(a_run("run-1"), WITHOUT_COLUMNS)

        assert destination.for_check("never").num_rows == 2
        assert destination.all().column("failed_checks").to_pylist() == [
            ["never"],
            ["never"],
        ]

    def test_large_outputs_are_split_into_parts(self, tmp_path: Path) -> None:
        destination = ParquetDataset(tmp_path, partition_by=(), max_rows_per_file=1)

        destination.receive(a_run("run-1"), FAILING)

        directory = tmp_path / "run_id=run-1"
        assert sorted(p.name for p in directory.iterdir()) == [
            "_manifest.json",
            "part-0.parquet",
            "part-1.parquet",
        ]
        assert destination.all().equals(FAILING.combined())

    def test_saves_what_parquet_holds_and_records_what_it_left_out(
        self, tmp_path: Path
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=())

        left_out = destination.receive(a_run("run-1"), MIXED)

        assert left_out == LEFT_OUT
        partition = tmp_path / "run_id=run-1"
        manifest = json.loads((partition / "_manifest.json").read_text())
        assert manifest["left_out"] == LEFT_OUT
        written = pq.read_table(partition / "part-0.parquet")
        assert written.schema.names == ["licence", "region", "failed_checks"]
        assert written.column("region").to_pylist() == ["East", "West"]

    def test_the_manifest_records_provenance_files_and_rows(
        self, tmp_path: Path
    ) -> None:
        ParquetDataset(tmp_path, partition_by=()).receive(a_run("run-1"), FAILING)

        manifest = json.loads(
            (tmp_path / "run_id=run-1" / "_manifest.json").read_text()
        )

        assert manifest["schema_version"] == 1
        assert manifest["run_id"] == "run-1"
        assert manifest["check_ids"] == ["not_null:sku", "matches:sku"]
        assert manifest["files"] == ["part-0.parquet"]
        assert manifest["rows"] == 2

    def test_the_run_fields_read_exactly_as_in_the_json_report(
        self, tmp_path: Path
    ) -> None:
        eastern = timezone(timedelta(hours=-4))
        snapshot = SnapshotInfo(
            source="https://example.org/orders.csv",
            taken_at=datetime(2026, 10, 19, 9, 0, 0, 250000, tzinfo=eastern),
            sha256="0" * 64,
            details={"member": "orders.csv", "encoding": "cp1252"},
        )
        run = replace(
            a_run("run-1", snapshot=snapshot),
            started_at=datetime(2026, 10, 19, 8, 59, 59, 1, tzinfo=eastern),
            finished_at=datetime(2026, 10, 19, 9, 0, 1, tzinfo=eastern),
        )

        ParquetDataset(tmp_path, partition_by=()).receive(run, FAILING)

        manifest = json.loads(
            (tmp_path / "run_id=run-1" / "_manifest.json").read_text()
        )
        part = pq.read_schema(tmp_path / "run_id=run-1" / "part-0.parquet")
        metadata = json.loads((part.metadata or {})[b"quollara"])
        report = run.to_dict()
        for field in (
            "run_id",
            "suite",
            "dataset",
            "runtime",
            "quollara_version",
            "started_at",
            "snapshot",
        ):
            assert manifest[field] == metadata[field] == report[field], field
        # Export metadata identifies the run; only the returned run result can
        # report completion after these artifacts have finished being written.
        for field in ("finished_at", "duration_seconds", "failing_rows", "status"):
            assert field not in manifest
            assert field not in metadata

    def test_the_manifest_is_written_last_and_a_failed_run_leaves_nothing(
        self,
        tmp_path: Path,
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=(), max_rows_per_file=1)
        real = pq.write_table
        calls = 0
        manifest_before_failure: list[bool] = []

        def fail_on_the_second_part(
            table: pa.Table, path: str, **kwargs: object
        ) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                manifest = tmp_path / "run_id=run-1" / "_manifest.json"
                manifest_before_failure.append(manifest.exists())
                raise OSError("connection reset")
            real(table, path, **kwargs)  # type: ignore[arg-type]

        with (
            patch(
                "quollara.export.parquet_dataset.pq.write_table",
                side_effect=fail_on_the_second_part,
            ),
            pytest.raises(ExportError, match="connection reset"),
        ):
            destination.receive(a_run("run-1"), FAILING)

        # While parts were still being written, no manifest claimed completeness.
        assert manifest_before_failure == [False]
        # The root reserves its layout even when a run fails; no run files remain.
        assert files_under(tmp_path) == ["_quollara_dataset.json"]
        assert destination.run_id is None

    def test_a_failed_cleanup_leaves_the_write_error_to_report(
        self, tmp_path: Path
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=())
        destination.receive(a_run("run-0"), FAILING)
        # A file where the run's directory goes: the run cannot write there,
        # and the cleanup cannot remove it as a directory.
        (tmp_path / "run_id=run-1").write_text("someone else's")

        with pytest.raises(ExportError, match=r"run_id=run-1.*non-directory entry"):
            destination.receive(a_run("run-1"), FAILING)

        assert (tmp_path / "run_id=run-1").read_text() == "someone else's"
        assert destination.run_id == "run-0"

    def test_a_partition_without_its_manifest_is_not_read_back(
        self, tmp_path: Path
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_by=())
        destination.receive(a_run("run-1"), FAILING)

        (tmp_path / "run_id=run-1" / "_manifest.json").unlink()

        with pytest.raises(LookupError, match="cannot be read back, or is incomplete"):
            destination.all()

    @pytest.mark.parametrize("column", ["run_date", "run_id"])
    def test_a_column_named_like_a_partition_key_fails(
        self, tmp_path: Path, column: str
    ) -> None:
        failing = FailingRows(
            rows=pa.table({column: ["x"]}), indices={"c": pa.array([0])}
        )

        with pytest.raises(ExportError, match=f"a column named '{column}'"):
            ParquetDataset(tmp_path).receive(a_run("run-1"), failing)

    @pytest.mark.parametrize("partition_by", [("run_date",), ()])
    def test_mandatory_run_id_collision_gives_working_advice_and_keeps_metrics(
        self, tmp_path: Path, partition_by: Sequence[PartitionKey]
    ) -> None:
        result = qa.run(
            qa.Suite(
                "business IDs",
                dataset=qa.sources.InMemory({"run_id": ["business-1", None]}),
                checks=[qa.rules.NotNull("run_id")],
            ),
            failing_rows=ParquetDataset(tmp_path, partition_by=partition_by),
        )

        check = result.check("not_null:run_id")
        assert result.status is qa.Status.ERROR
        assert (result.read_error, result.runtime_error) == (None, None)
        assert result.failing_rows is not None
        error = result.failing_rows.error
        assert error is not None
        assert "run_id is mandatory, even with partition_by=()" in error
        assert "partition_names['run_id']" in error
        assert "qa.export.Parquet" in error
        assert "choose partition_by without it" not in error
        assert (check.observed, check.failing_count) == (0.5, 1)
        assert files_under(tmp_path) == []

    def test_an_optional_partition_collision_can_be_removed_or_renamed(
        self,
        tmp_path: Path,
    ) -> None:
        failing = FailingRows(
            rows=pa.table({"run_date": ["business date"]}), indices={"c": pa.array([0])}
        )
        with pytest.raises(ExportError, match="remove 'run_date' from partition_by"):
            ParquetDataset(tmp_path).receive(a_run("run-1"), failing)

        destination = ParquetDataset(tmp_path, partition_by=())
        destination.receive(a_run("run-1"), failing)
        assert destination.for_check("c").equals(failing.rows)

    def test_an_s3_dataset_is_written_through_a_uri(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        destination = ParquetDataset(f"s3://{bucket}/quality/orders/", partition_by=())

        destination.receive(a_run("run-1"), FAILING)

        assert destination.location == f"s3://{bucket}/quality/orders/run_id=run-1"
        listed = s3.filesystem.get_file_info(
            pafs.FileSelector(f"{bucket}/quality/orders", recursive=True)
        )
        assert sorted(info.base_name for info in listed if info.is_file) == [
            "_manifest.json",
            "_quollara_dataset.json",
            "part-0.parquet",
        ]
        assert destination.all().equals(FAILING.combined())

    def test_a_run_records_its_partition_and_the_snapshot(self, tmp_path: Path) -> None:
        source = tmp_path / "orders.csv"
        source.write_bytes(b"order_id,sku\n1,A-1\n2,\n")
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.File(source),
            checks=[qa.rules.NotNull("sku")],
        )

        result = qa.run(suite, failing_rows=ParquetDataset(tmp_path / "quality"))

        assert result.failing_rows is not None
        partition = Path(result.failing_rows.location)
        manifest = json.loads((partition / "_manifest.json").read_text())
        assert result.snapshot is not None
        assert manifest["snapshot"]["sha256"] == result.snapshot.sha256
        saved = section(qa.report.to_text(result, width=300), "Failing rows")
        assert saved["Saved to"] == result.failing_rows.location
