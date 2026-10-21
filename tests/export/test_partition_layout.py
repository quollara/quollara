from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.dataset as ds
import pytest
from support.results import a_run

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


@pytest.mark.parametrize("existing", ["a run without its layout", "another file"])
def test_a_root_with_files_but_no_layout_is_refused(
    tmp_path: Path, existing: str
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
