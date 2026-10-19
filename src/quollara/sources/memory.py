"""Data that is already in memory, such as a DataFrame, as a dataset."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

import pyarrow as pa


class ArrowStreamExportable(Protocol):
    """An object that exports the Arrow C stream interface.

    Polars and pandas DataFrames, DuckDB relations, and pyarrow tables and
    readers all implement it, so they can be converted without Quollara
    importing their libraries.
    """

    def __arrow_c_stream__(self, requested_schema: object | None = None) -> object:
        """Exports the data as an Arrow C stream capsule."""
        ...


type TabularData = (
    pa.Table
    | pa.RecordBatchReader
    | ArrowStreamExportable
    | Mapping[str, Sequence[Any]]
)
"""Data that :class:`InMemory` accepts."""


class InMemory:
    """A dataset over data that is already in memory.

    The data is converted to an Arrow table once, when the dataset is created,
    and the dataset can then be read any number of times. Record batches in
    the input are preserved.

    Inputs other than pyarrow tables and readers are copied, so later changes
    to the original object are not seen. Conversion alone is not enough:
    pandas shares numeric columns with Arrow without copying them. pyarrow
    tables are immutable and are used as they are.

    Example::

        import polars as pl
        import quollara as qa

        licences = qa.sources.InMemory(pl.read_csv("licences.csv"), name="licences")
    """

    def __init__(self, data: TabularData, *, name: str = "in_memory") -> None:
        """Snapshots ``data`` as an Arrow table.

        Args:
            data: A pyarrow ``Table`` or ``RecordBatchReader``; a Polars,
                pandas, or other DataFrame exporting ``__arrow_c_stream__``; or
                a mapping of column names to column values.
            name: Dataset name, used in results and reports.

        Raises:
            TypeError: If ``data`` is not a supported kind of tabular data.
            ValueError: If ``name`` is empty, or ``data`` is malformed, for
                example columns of different lengths.
        """
        if not name:
            raise ValueError("dataset name must be a non-empty string")
        if isinstance(data, (pa.Table, pa.RecordBatchReader)):
            self._table = pa.table(data)
        else:
            self._table = _copy(_to_table(data))
        self._name = name

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    def read(self) -> pa.RecordBatchReader:
        """Returns a new reader over the snapshot, positioned at the start."""
        return pa.RecordBatchReader.from_batches(
            self._table.schema, self._table.to_batches()
        )

    def __repr__(self) -> str:
        """Returns a summary of the dataset's name and shape."""
        table = self._table
        return (
            f"InMemory(name={self._name!r}, rows={table.num_rows}, "
            f"columns={table.num_columns})"
        )


def _to_table(data: ArrowStreamExportable | Mapping[str, Sequence[Any]]) -> pa.Table:
    if isinstance(data, Mapping):
        data = dict(data)
    try:
        return pa.table(data)
    except TypeError as exc:
        raise TypeError(
            f"InMemory cannot read {type(data).__name__}; expected a pyarrow "
            "Table or RecordBatchReader, a DataFrame exporting "
            "__arrow_c_stream__, or a mapping of column names to values"
        ) from exc


def _copy(table: pa.Table) -> pa.Table:
    memory = pa.default_cpu_memory_manager()
    batches = [batch.copy_to(memory) for batch in table.to_batches()]
    return pa.Table.from_batches(batches, schema=table.schema)
