"""Data that is already in memory, such as a DataFrame, as a dataset."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.delivery import DeliveryKind
from quollara.core.errors import ErrorType, SourceError
from quollara.core.result import Consistency, SourceInfo, SourceKind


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
"""Data that ``InMemory`` accepts."""


class InMemory:
    """Data already in memory, such as a DataFrame, checked as it is at each run.

    Each run converts the object to Arrow, sharing its memory where the
    layouts match, so a run checks the object as it is then. The dataset
    holds the object, not a variable: after ``df = df[...]`` it still refers
    to the original DataFrame. Changing the object during a run has
    undefined results.

    A pyarrow ``RecordBatchReader``, which can be read only once, and a
    mapping of column names to values are converted to a table when the
    dataset is created.

    Example:
        ```python
        orders = qa.sources.InMemory(df, name="orders")  # exports Arrow
        orders = qa.sources.InMemory({"order_id": [1, 2, None]}, name="orders")
        ```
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
        self._kind = type(data).__name__
        self._name = name

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A table: ``qa.delivery.Table()`` or ``TablePartition()`` finds it."""
        return "table"

    def snapshot(self) -> Snapshot:
        """Converts the object, as it is now, to an Arrow table.

        Returns:
            The data, recorded as coming from ``in-memory <type>``, such as
            ``in-memory DataFrame``, at the time of the conversion. In-memory
            data has no modification time and no fingerprint.

        Raises:
            SourceError: If the object's current contents cannot be converted
                to Arrow, for example a column mixing numbers and text.
        """
        data = self._data
        if isinstance(data, pa.Table):
            table = data
        else:
            try:
                table = pa.RecordBatchReader.from_stream(data).read_all()
            except (pa.ArrowException, TypeError, ValueError) as exc:
                # Arrow's message can quote the values; the run logs it.
                raise SourceError(
                    f"could not convert the {self._kind} to Arrow "
                    f"({type(exc).__name__})",
                    error_type=ErrorType.NOT_SUPPORTED,
                ) from exc
        converted_at = _utc_now()
        info = SourceInfo(
            name=f"in-memory {self._kind}",
            kind=SourceKind.IN_MEMORY,
            taken_at=converted_at,
            data_as_of=converted_at,
            consistency=Consistency.SHARED_MEMORY,
        )
        return Snapshot(table, info)

    def __repr__(self) -> str:
        """Returns the dataset's name and the type of object it holds."""
        return f"InMemory(name={self._name!r}, data={self._kind})"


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


def _utc_now() -> datetime:
    return datetime.now(UTC)
