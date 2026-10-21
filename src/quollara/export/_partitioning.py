"""Stable physical names for a Parquet dataset's logical partition facts."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC
from typing import Any, Literal
from urllib.parse import quote

import pyarrow.fs as pafs

from quollara.core.errors import ExportError
from quollara.core.result import RunResult
from quollara.export._storage import join

type PartitionKey = Literal["suite", "dataset", "run_date"]
type PartitionField = Literal["suite", "dataset", "run_date", "run_id"]

LAYOUT_FILE = "_quollara_dataset.json"


@dataclass(frozen=True)
class PartitionLayout:
    """The ordered partition facts and their stable directory/column names."""

    keys: tuple[PartitionKey, ...]
    names: tuple[str, ...]

    @classmethod
    def of(
        cls,
        keys: Sequence[PartitionKey],
        names: Mapping[PartitionField, str] | None,
    ) -> PartitionLayout:
        """Validate and copy a destination's configuration without accessing storage.

        Raises:
            ValueError: Keys or names are invalid, inactive, or repeated.
        """
        selected = tuple(keys)
        if any(key not in ("suite", "dataset", "run_date") for key in selected) or len(
            set(selected)
        ) != len(selected):
            raise ValueError(
                "partition_by must list distinct keys among 'suite', 'dataset', "
                f"and 'run_date'; got {selected!r}"
            )
        fields: tuple[PartitionField, ...] = (*selected, "run_id")
        overrides = dict(names or {})
        if any(field not in fields for field in overrides):
            raise ValueError(
                "partition_names may only name selected partition_by keys and run_id"
            )
        physical = tuple(overrides.get(field, field) for field in fields)
        # Leading underscores/dots make Hive readers silently ignore directories.
        if any(
            not isinstance(name, str)
            or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) is None
            for name in physical
        ):
            raise ValueError(
                "partition_names values must start with an ASCII letter and contain "
                "only ASCII letters, digits, and underscores"
            )
        if len(set(physical)) != len(physical):
            raise ValueError("partition_names must resolve to distinct physical names")
        return cls(selected, physical)

    @property
    def mapping(self) -> dict[str, str]:
        """Map logical facts to physical names, including mandatory run_id."""
        return dict(zip((*self.keys, "run_id"), self.names, strict=True))

    def record(self) -> dict[str, Any]:
        """Return the additive layout fields stored in export provenance."""
        return {"partition_by": list(self.keys), "partition_names": self.mapping}

    def partition(self, result: RunResult) -> tuple[str, ...]:
        """Return Hive directory segments with encoded values and configured names."""
        values = {
            "suite": result.suite,
            "dataset": result.dataset,
            "run_date": result.started_at.astimezone(UTC).date().isoformat(),
            "run_id": result.run_id,
        }
        return tuple(
            f"{physical}={quote(values[logical], safe='')}"
            for logical, physical in self.mapping.items()
        )

    def validate_columns(self, columns: Sequence[str]) -> None:
        """Reject collisions without renaming the source or writing anything.

        Raises:
            ExportError: A written column conflicts with a partition column.
        """
        for logical, physical in self.mapping.items():
            if physical not in columns:
                continue
            advice = (
                "run_id is mandatory, even with partition_by=(); "
                if logical == "run_id"
                else f"remove {logical!r} from partition_by, or "
            )
            raise ExportError(
                f"the dataset has a column named {physical!r}, which is also a "
                f"partition key for {logical!r}; {advice}"
                f"choose a different physical name with partition_names[{logical!r}], "
                "or use qa.export.Parquet for a single file"
            )

    def ensure(self, filesystem: pafs.FileSystem, root: str) -> None:
        """Checks or reserves a root's layout before a run writes to it.

        A root that holds no files is reserved for this layout. Creating it
        must be serialized by the caller: Arrow filesystems offer no portable
        conditional create. The reservation remains if the run then fails.

        Raises:
            ExportError: The root has another layout, unreadable layout
                metadata, or files but no layout.
            OSError: Storage cannot be inspected or written.
        """
        path = join(root, LAYOUT_FILE)
        expected = {"schema_version": 1, **self.record()}
        if filesystem.get_file_info(path).type != pafs.FileType.NotFound:
            actual = _read_record(filesystem, path)
            if actual != expected:
                raise ExportError(
                    "the export root has a different or unsupported partition layout; "
                    "use its existing partition_by and partition_names, or a new root"
                )
            return
        files = filesystem.get_file_info(
            pafs.FileSelector(root, recursive=True, allow_not_found=True)
        )
        if any(info.type == pafs.FileType.File for info in files):
            raise ExportError(
                f"the export root holds files but no {LAYOUT_FILE}; write to a "
                "new or empty root"
            )
        if filesystem.type_name == "local":
            filesystem.create_dir(root, recursive=True)
            temporary = f"{path}.{uuid.uuid4().hex}.tmp"
            try:
                _write_record(filesystem, temporary, expected)
                filesystem.move(temporary, path)
            finally:
                if filesystem.get_file_info(temporary).type != pafs.FileType.NotFound:
                    filesystem.delete_file(temporary)
        else:
            _write_record(filesystem, path, expected)


def _read_record(filesystem: pafs.FileSystem, path: str) -> dict[str, Any]:
    with filesystem.open_input_stream(path) as stream:
        try:
            record = json.loads(stream.read())
        except (ValueError, UnicodeError) as exc:
            raise ExportError(f"invalid export layout metadata at {path!r}") from exc
    if not isinstance(record, dict):
        raise ExportError(f"invalid export layout metadata at {path!r}")
    return record


def _write_record(
    filesystem: pafs.FileSystem, path: str, record: Mapping[str, Any]
) -> None:
    with filesystem.open_output_stream(path) as stream:
        stream.write(json.dumps(record, indent=2).encode())
