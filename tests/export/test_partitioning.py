import json
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest
from support.results import a_run
from support.s3 import LocalS3

from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.export import ParquetDataset

LAYOUT_FILE = "_quollara_dataset.json"


FAILING = FailingRows(
    rows=pa.table({"order_id": [2], "sku": [None]}),
    indices={"not_null:sku": pa.array([0])},
)


def file_contents(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def business_rows() -> FailingRows:
    """Business IDs deliberately have the default run partition's name."""
    fields: list[pa.Field[Any]] = [
        pa.field("run_id", pa.string(), metadata={b"meaning": b"business ID"}),
        pa.field("score", pa.int64()),
    ]
    schema = pa.schema(fields, metadata={b"publisher": b"example"})
    rows = pa.table(
        {"run_id": ["business-1", "business-2"], "score": [None, -1]},
        schema=schema,
    )
    return FailingRows(
        rows=rows,
        indices={"not_null:score": pa.array([0]), "between:score": pa.array([1])},
    )


class TestPartitionLayout:
    @pytest.mark.parametrize("existing", ["a run without its layout", "another file"])
    def test_a_root_with_files_but_no_layout_is_refused(
        self, tmp_path: Path, existing: str
    ) -> None:
        if existing == "another file":
            (tmp_path / "notes.txt").write_text("kept")
        else:
            ParquetDataset(tmp_path).receive(a_run("run-1"), FAILING)
            (tmp_path / LAYOUT_FILE).unlink()
        original = file_contents(tmp_path)
        destination = ParquetDataset(tmp_path)

        with pytest.raises(ExportError, match="holds files but no _quollara_dataset"):
            destination.receive(a_run("run-2"), FAILING)

        assert file_contents(tmp_path) == original
        assert destination.run_id is None

    @pytest.mark.parametrize(
        "record",
        [
            b"{",
            b"\xff",
            b"[]",
            b'{"schema_version": 2, "partition_by": ["run_date"], '
            b'"partition_names": {"run_date": "run_date", "run_id": "run_id"}}',
            b'{"schema_version": 1}',
        ],
        ids=[
            "invalid JSON",
            "invalid encoding",
            "not an object",
            "future version",
            "partial",
        ],
    )
    def test_invalid_or_unsupported_root_metadata_is_never_overwritten(
        self, tmp_path: Path, record: bytes
    ) -> None:
        ParquetDataset(tmp_path).receive(a_run("run-1"), FAILING)
        (tmp_path / LAYOUT_FILE).write_bytes(record)
        original = file_contents(tmp_path)

        with pytest.raises(
            ExportError, match=r"invalid export layout|unsupported partition"
        ):
            ParquetDataset(tmp_path).receive(a_run("run-2"), FAILING)

        assert file_contents(tmp_path) == original

    def test_a_failed_first_run_reserves_its_layout_and_can_be_retried(
        self,
        tmp_path: Path,
    ) -> None:
        destination = ParquetDataset(
            tmp_path, partition_names={"run_id": "quollara_run_id"}
        )
        with (
            patch(
                "quollara.export.parquet_dataset.pq.write_table",
                autospec=True,
                side_effect=OSError("storage unavailable"),
            ),
            pytest.raises(ExportError, match="storage unavailable"),
        ):
            destination.receive(a_run("run-1"), FAILING)

        reserved = file_contents(tmp_path)
        assert set(reserved) == {LAYOUT_FILE}
        assert destination.run_id is None
        with pytest.raises(
            ExportError, match="different or unsupported partition layout"
        ):
            ParquetDataset(tmp_path).receive(a_run("run-2"), FAILING)
        assert file_contents(tmp_path) == reserved

        destination.receive(a_run("run-3"), FAILING)

        assert destination.run_id == "run-3"
        assert destination.all().equals(FAILING.combined())
        table = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
        assert table.column("quollara_run_id").to_pylist() == ["run-3"]
        assert (tmp_path / LAYOUT_FILE).read_bytes() == reserved[LAYOUT_FILE]

    def test_two_runs_preserve_business_ids_and_scan_together(
        self, tmp_path: Path, business_rows: FailingRows
    ) -> None:
        for run_id in ("run-1", "run-2"):
            destination = ParquetDataset(
                tmp_path, partition_names={"run_id": "quollara_run_id"}
            )
            destination.receive(a_run(run_id), business_rows)

            assert destination.all().equals(
                business_rows.combined(), check_metadata=True
            )
            for check_id in business_rows.check_ids:
                assert destination.for_check(check_id).equals(
                    business_rows.for_check(check_id), check_metadata=True
                )

        rows = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
        assert sorted(
            zip(
                rows.column("run_id").to_pylist(),
                rows.column("quollara_run_id").to_pylist(),
                strict=True,
            )
        ) == [
            ("business-1", "run-1"),
            ("business-1", "run-2"),
            ("business-2", "run-1"),
            ("business-2", "run-2"),
        ]
        assert rows.column("run_date").to_pylist() == ["2026-10-19"] * 4

    def test_every_selected_partition_can_have_a_stable_physical_name(
        self,
        tmp_path: Path,
    ) -> None:
        names: dict[Literal["suite", "dataset", "run_date", "run_id"], str] = {
            "suite": "qa_suite",
            "dataset": "qa_dataset",
            "run_date": "qa_run_date",
            "run_id": "qa_run_id",
        }
        rows = pa.table({key: [f"business {key}"] for key in names})
        failing = FailingRows(rows=rows, indices={"check": pa.array([0])})
        destination = ParquetDataset(
            tmp_path,
            partition_by=("suite", "dataset", "run_date"),
            partition_names=names,
        )

        destination.receive(a_run("run 1"), failing)

        directory = (
            tmp_path
            / "qa_suite=orders"
            / "qa_dataset=orders.csv"
            / "qa_run_date=2026-10-19"
            / "qa_run_id=run%201"
        )
        assert destination.location == str(directory)
        assert destination.for_check("check").equals(rows, check_metadata=True)
        scanned = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
        assert scanned.select(list(names)).equals(rows)
        assert scanned.column("qa_run_id").to_pylist() == ["run 1"]
        assert scanned.column("qa_suite").to_pylist() == ["orders"]
        assert scanned.column("qa_dataset").to_pylist() == ["orders.csv"]
        assert scanned.column("qa_run_date").to_pylist() == ["2026-10-19"]

        manifest = json.loads((directory / "_manifest.json").read_text())
        metadata = pq.read_schema(directory / "part-0.parquet").metadata
        assert metadata is not None
        provenance = json.loads(metadata[b"quollara"])
        configuration = json.loads((tmp_path / "_quollara_dataset.json").read_text())
        for record in (manifest, provenance, configuration):
            assert record["partition_by"] == ["suite", "dataset", "run_date"]
            assert record["partition_names"] == names

    def test_unspecified_names_keep_their_defaults_in_provenance(
        self, tmp_path: Path, business_rows: FailingRows
    ) -> None:
        destination = ParquetDataset(
            tmp_path, partition_names={"run_id": "quollara_run_id"}
        )
        destination.receive(a_run(), business_rows)

        manifest = json.loads(
            (Path(destination.location) / "_manifest.json").read_text()
        )
        assert manifest["partition_by"] == ["run_date"]
        assert manifest["partition_names"] == {
            "run_date": "run_date",
            "run_id": "quollara_run_id",
        }

    def test_changing_the_callers_mapping_does_not_change_the_destination(
        self, tmp_path: Path, business_rows: FailingRows
    ) -> None:
        names: dict[Literal["suite", "dataset", "run_date", "run_id"], str] = {
            "run_id": "quollara_run_id"
        }
        destination = ParquetDataset(tmp_path, partition_names=names)
        names["run_id"] = "run_id"
        names["run_date"] = "another_date"

        destination.receive(a_run(), business_rows)

        assert destination.location.endswith(
            "/run_date=2026-10-19/quollara_run_id=run-1"
        )
        assert destination.for_check("not_null:score").equals(
            business_rows.for_check("not_null:score"), check_metadata=True
        )

    @pytest.mark.parametrize("key", ["region", "suite", "dataset"])
    def test_only_selected_partition_keys_can_be_renamed(
        self, tmp_path: Path, key: str
    ) -> None:
        with pytest.raises(ValueError, match="partition_names"):
            ParquetDataset(tmp_path, partition_names={key: "qa_metadata"})  # type: ignore[dict-item]

    @pytest.mark.parametrize(
        "name", ["", "0run", "_hidden", "run-id", "run/id", "run=id", "rún", 3]
    )
    def test_names_are_portable_visible_hive_identifiers(
        self, tmp_path: Path, name: Any
    ) -> None:
        with pytest.raises(ValueError, match="partition_names"):
            ParquetDataset(tmp_path, partition_names={"run_id": name})

    @pytest.mark.parametrize(
        "names",
        [
            {"run_id": "run_date"},
            {"run_id": "qa_metadata", "run_date": "qa_metadata"},
        ],
    )
    def test_effective_partition_names_must_be_distinct(
        self, tmp_path: Path, names: dict[str, str]
    ) -> None:
        with pytest.raises(ValueError, match="partition_names"):
            ParquetDataset(tmp_path, partition_names=names)  # type: ignore[arg-type]

    @pytest.mark.parametrize("alias", ["score", "failed_checks"])
    def test_partition_names_cannot_collide_with_any_written_column(
        self, tmp_path: Path, business_rows: FailingRows, alias: str
    ) -> None:
        destination = ParquetDataset(tmp_path, partition_names={"run_id": alias})

        with pytest.raises(ExportError, match=alias):
            destination.receive(a_run(), business_rows)

        assert not list(tmp_path.rglob("*.parquet"))
        assert destination.run_id is None

    @pytest.mark.parametrize("change", ["physical name", "partition keys"])
    def test_a_new_destination_cannot_change_an_existing_roots_layout(
        self, tmp_path: Path, business_rows: FailingRows, change: str
    ) -> None:
        original = ParquetDataset(
            tmp_path, partition_names={"run_id": "quollara_run_id"}
        )
        original.receive(a_run("run-1"), business_rows)
        before = {
            path.relative_to(tmp_path): path.read_bytes()
            for path in tmp_path.rglob("*")
            if path.is_file()
        }
        changed = (
            ParquetDataset(tmp_path, partition_names={"run_id": "other_run_id"})
            if change == "physical name"
            else ParquetDataset(
                tmp_path, partition_by=(), partition_names={"run_id": "quollara_run_id"}
            )
        )

        with pytest.raises(ExportError, match="partition"):
            changed.receive(a_run("run-2"), business_rows)

        after = {
            path.relative_to(tmp_path): path.read_bytes()
            for path in tmp_path.rglob("*")
            if path.is_file()
        }
        assert after == before
        assert changed.run_id is None
        assert original.for_check("not_null:score").equals(
            business_rows.for_check("not_null:score"), check_metadata=True
        )

    def test_renamed_partitions_also_preserve_business_ids_on_s3(
        self, s3: LocalS3, business_rows: FailingRows
    ) -> None:
        root = f"{s3.new_bucket()}/quality"
        for run_id in ("run-1", "run-2"):
            destination = ParquetDataset(
                root,
                filesystem=s3.filesystem,
                partition_names={"run_id": "quollara_run_id"},
            )
            destination.receive(a_run(run_id), business_rows)
            assert destination.for_check("between:score").equals(
                business_rows.for_check("between:score"), check_metadata=True
            )

        rows = ds.dataset(
            root, filesystem=s3.filesystem, format="parquet", partitioning="hive"
        ).to_table()
        assert sorted(rows.column("run_id").to_pylist(), key=str) == [
            "business-1",
            "business-1",
            "business-2",
            "business-2",
        ]
        assert sorted(rows.column("quollara_run_id").to_pylist(), key=str) == [
            "run-1",
            "run-1",
            "run-2",
            "run-2",
        ]
