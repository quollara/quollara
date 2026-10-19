"""Data that is already in memory, such as a DataFrame, as a dataset."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

import pyarrow as pa

from quollara.core.errors import SourceError


class ArrowStreamExportable(Protocol):
    """An object that exports the Arrow C stream interface.

    Any object implementing ``__arrow_c_stream__`` can be converted to Arrow
    without Quollara knowing, or importing, the library that produced it.
    """

    def __arrow_c_stream__(self, requested_schema: object | None = None) -> object:
        """Exports the data as an Arrow C stream capsule."""
        ...


type TabularData = (
    pa.Table | pa.RecordBatchReader | ArrowStreamExportable | Mapping[str, Any]
)
"""Data that :class:`InMemory` accepts."""


class InMemory:
    """A handle to data that is already in memory, such as a DataFrame.

    The dataset keeps a reference to your object and converts it to Arrow
    each time it is read. A run therefore checks the object as it is when the
    run happens, just as other sources read their data at run time.
    Conversion shares memory with the object wherever its layout already
    matches Arrow's, so the dataset holds no copy of your data.

    Some inputs are converted once, when the dataset is created:

    - A pyarrow ``RecordBatchReader`` can only be consumed once, so it is
      read into a table that can be checked repeatedly.
    - A mapping of column names to values is converted into a table. Python
      lists must be copied anyway, and malformed input fails immediately.

    pyarrow tables are immutable and are used as they are.

    The dataset holds the object, not a variable: after ``df = df[...]`` it
    still refers to the original DataFrame. Changing the object while a run
    reads it has undefined results.

    Example::

        orders = qa.sources.InMemory(df, name="orders")  # exports Arrow
        orders = qa.sources.InMemory({"order_id": [1, 2, None]}, name="orders")
    """

    def __init__(self, data: TabularData, *, name: str = "in_memory") -> None:
        """Creates a handle to ``data``.

        Args:
            data: A pyarrow ``Table`` or ``RecordBatchReader``; any object
                exporting the Arrow C stream interface
                (``__arrow_c_stream__``), such as a DataFrame; or a mapping of
                column names to column values.
            name: Dataset name, used in results and reports.

        Raises:
            TypeError: If ``data`` is not a supported kind of tabular data.
            ValueError: If ``name`` is empty, or a mapping is malformed, for
                example columns of different lengths.
        """
        if not name:
            raise ValueError("dataset name must be a non-empty string")
        self._data = _prepare(data)
        self._name = name

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    def read(self) -> pa.RecordBatchReader:
        """Streams the data as it is now, as Arrow record batches.

        Returns:
            A new reader positioned at the start of the data.

        Raises:
            SourceError: If the object's current contents cannot be converted
                to Arrow, for example a column mixing numbers and text.
        """
        data = self._data
        if isinstance(data, pa.Table):
            return pa.RecordBatchReader.from_batches(data.schema, data.to_batches())
        try:
            return pa.RecordBatchReader.from_stream(data)
        except (pa.ArrowException, TypeError, ValueError) as exc:
            raise SourceError(
                f"could not convert dataset {self._name!r} to Arrow: {exc}"
            ) from exc

    def __repr__(self) -> str:
        """Returns the dataset's name and the type of object it holds."""
        return f"InMemory(name={self._name!r}, data={type(self._data).__name__})"


def _prepare(data: TabularData) -> pa.Table | ArrowStreamExportable:
    if isinstance(data, pa.RecordBatchReader):
        return data.read_all()
    if isinstance(data, pa.Table):
        return data
    if isinstance(data, Mapping):
        return pa.table(dict(data))
    if hasattr(data, "__arrow_c_stream__"):
        return data
    raise TypeError(
        f"InMemory cannot read {type(data).__name__}; expected a pyarrow "
        "Table or RecordBatchReader, a DataFrame exporting "
        "__arrow_c_stream__, or a mapping of column names to values"
    )
