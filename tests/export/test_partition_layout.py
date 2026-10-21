import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest
from support.results import a_run

from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.export import ParquetDataset
from quollara.export.parquet_dataset import PartitionKey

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


def write_legacy_run(
    root: Path,
    *,
    run_id: str = "run-1",
    partition_by: Sequence[PartitionKey] = ("run_date",),
) -> None:
    """Create the old public layout without new root or run layout metadata."""
    ParquetDataset(root, partition_by=partition_by).receive(a_run(run_id), FAILING)
    (root / LAYOUT_FILE).unlink()
    for manifest in root.rglob("_manifest.json"):
        record = json.loads(manifest.read_text())
        record.pop("partition_by")
        record.pop("partition_names")
        manifest.write_text(json.dumps(record))
    for part in root.rglob("*.parquet"):
        table = pq.ParquetFile(part).read()
        metadata = dict(table.schema.metadata or {})
        record = json.loads(metadata[b"quollara"])
        record.pop("partition_by")
        record.pop("partition_names")
        metadata[b"quollara"] = json.dumps(record).encode()
        pq.write_table(table.replace_schema_metadata(metadata), part)


@pytest.mark.parametrize("partition_by", [("run_date",), (), ("suite", "dataset")])
def test_a_legacy_root_can_append_without_rewriting_old_runs(
    tmp_path: Path, partition_by: Sequence[PartitionKey]
) -> None:
    write_legacy_run(tmp_path, partition_by=partition_by)
    original = file_contents(tmp_path)
    destination = ParquetDataset(tmp_path, partition_by=partition_by)

    destination.receive(a_run("run-2"), FAILING)

    assert all(
        (tmp_path / name).read_bytes() == data for name, data in original.items()
    )
    assert destination.all().equals(FAILING.combined())
    table = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
    assert table.column("order_id").to_pylist() == [2, 2]
    assert set(table.column("run_id").to_pylist()) == {"run-1", "run-2"}
    root_record = json.loads((tmp_path / LAYOUT_FILE).read_text())
    assert root_record == {
        "schema_version": 1,
        "partition_by": list(partition_by),
        "partition_names": {key: key for key in (*partition_by, "run_id")},
    }


def test_a_legacy_root_cannot_adopt_new_partition_names(tmp_path: Path) -> None:
    write_legacy_run(tmp_path)
    original = file_contents(tmp_path)
    destination = ParquetDataset(
        tmp_path, partition_names={"run_id": "quollara_run_id"}
    )

    with pytest.raises(ExportError, match="incompatible or invalid legacy"):
        destination.receive(a_run("run-2"), FAILING)

    assert file_contents(tmp_path) == original
    assert destination.run_id is None


def test_mixed_legacy_layouts_cannot_be_adopted(tmp_path: Path) -> None:
    root = tmp_path / "quality"
    other = tmp_path / "other"
    write_legacy_run(root)
    write_legacy_run(other, run_id="run-2", partition_by=("suite",))
    shutil.copytree(other, root, dirs_exist_ok=True)
    original = file_contents(root)

    with pytest.raises(ExportError, match="incompatible or invalid legacy"):
        ParquetDataset(root).receive(a_run("run-3"), FAILING)

    assert file_contents(root) == original


@pytest.mark.parametrize("problem", ["unknown file", "unmarked part", "missing part"])
def test_unrecognized_or_incomplete_legacy_files_block_adoption(
    tmp_path: Path, problem: str
) -> None:
    write_legacy_run(tmp_path)
    if problem == "unknown file":
        pq.write_table(pa.table({"foreign": [1]}), tmp_path / "foreign.parquet")
    elif problem == "unmarked part":
        next(tmp_path.rglob("_manifest.json")).unlink()
    else:
        next(tmp_path.rglob("*.parquet")).unlink()
    original = file_contents(tmp_path)

    with pytest.raises(ExportError, match="unrecognized or incomplete legacy files"):
        ParquetDataset(tmp_path).receive(a_run("run-2"), FAILING)

    assert file_contents(tmp_path) == original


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
    tmp_path: Path, record: bytes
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
    with pytest.raises(ExportError, match="different or unsupported partition layout"):
        ParquetDataset(tmp_path).receive(a_run("run-2"), FAILING)
    assert file_contents(tmp_path) == reserved

    destination.receive(a_run("run-3"), FAILING)

    assert destination.run_id == "run-3"
    assert destination.all().equals(FAILING.combined())
    table = ds.dataset(tmp_path, format="parquet", partitioning="hive").to_table()
    assert table.column("quollara_run_id").to_pylist() == ["run-3"]
    assert (tmp_path / LAYOUT_FILE).read_bytes() == reserved[LAYOUT_FILE]
