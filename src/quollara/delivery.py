"""How a run finds a suite's delivery: one adapter per way of finding one.

Give one to ``qa.Delivery(availability=...)``. Each applies to one kind of
source, and a suite refuses one that does not apply to its dataset before
anything is read:

==========================  =====================  ==============================
Adapter                     Applies to             The delivery is there when
==========================  =====================  ==============================
``File()``                  ``File``               the file exists
``FileChangedSince(t)``     ``File``               it exists, last written at or
                                                   after ``t``
``Folder()``                ``Folder``             the folder holds files
``FilePartition(**v)``      ``Folder``             there are files for the values
``Table()``                 tables, DataFrames,    the table exists
                            data in memory
``TablePartition(**v)``     tables, DataFrames,    at least one row has the values
                            data in memory
==========================  =====================  ==============================

Example:
    ```python
    qa.Suite(
        "holdings_daily",
        dataset=holdings,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date),
            expected_schema=HOLDINGS,
        ),
        checks=[qa.rules.NotNull("account_id")],
    )
    ```

The scheduler that starts the run decides when to look and what for; an
adapter never reads a clock.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import ClassVar

import pyarrow as pa

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.delivery import (
    Availability,
    DeliveryKind,
    Finding,
    Looked,
    Partitioned,
    delivery_values,
    partition_condition,
    partition_words,
)
from quollara.core.errors import ErrorType, SourceError, SuiteDefinitionError
from quollara.core.result import Scalar

__all__ = [
    "File",
    "FileChangedSince",
    "FilePartition",
    "Folder",
    "Table",
    "TablePartition",
]


class _Named(Availability):
    """An adapter whose delivery is named by the values it is for.

    The values, such as ``month=date(2026, 11, 1)``, make the run's
    ``delivery_key``, so every run of one delivery, such as a rerun, has the
    same key, whatever the adapter. Without values the key is None: the
    suite has one delivery, never named.
    """

    def __init__(self, **values: Scalar) -> None:
        """Declares the values the delivery is for, such as ``month=run_month``.

        Raises:
            TypeError: If a value is None, or not a value a column can hold.
        """
        self._values = delivery_values(values)

    @property
    def values(self) -> Mapping[str, Scalar]:
        """The values the delivery is for, by name."""
        return self._values

    def parameters(self) -> Mapping[str, Scalar]:
        """Returns the values the delivery is for, by name."""
        return self._values

    def __repr__(self) -> str:
        """Returns the adapter as it is written."""
        return f"{type(self).__name__}({', '.join(self._arguments())})"

    def __eq__(self, other: object) -> bool:
        """Equal for the same kind of adapter, declared the same way."""
        return (
            isinstance(other, _Named)
            and type(other) is type(self)
            and other._identity() == self._identity()
        )

    def __hash__(self) -> int:
        """Hashes the kind and what was declared."""
        return hash((self.kind, self._identity()))

    def _arguments(self) -> list[str]:
        """The arguments as written, such as ``month=datetime.date(2026, 11, 1)``."""
        return [f"{name}={value!r}" for name, value in self._values.items()]

    def _identity(self) -> tuple[object, ...]:
        """What makes two adapters of one kind equal."""
        return tuple(self._values.items())


class _Partition(_Named):
    """An adapter that also finds the delivery by its values: a partition."""

    def __init__(self, **values: Scalar) -> None:
        """Declares the values of the delivery's files or rows, such as ``day=today``.

        Raises:
            TypeError: If no value is given, or one is None or not a value a
                column can hold.
        """
        if not values:
            raise TypeError(
                f"{type(self).__name__} needs the values of the delivery, such "
                f"as {type(self).__name__}(file_date=run_date)"
            )
        super().__init__(**values)
        self._condition = partition_condition(self._values)

    def selection(self) -> ir.Expr:
        """Returns the rows with these values: ``col == value``, joined by ``&``."""
        return self._condition

    def _words(self) -> str:
        return partition_words(self._values)


class File(_Named):
    """The delivery is a file, and it is there when the file exists.

    Example:
        ```python
        prices = qa.sources.File(f"/landing/prices_{run_date:%Y%m%d}.csv")
        qa.Delivery(availability=qa.delivery.File(file_date=run_date))
        ```
    """

    kind: ClassVar[str] = "file"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"file"})

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> is there"``."""
        return f"{dataset} is there"


class FileChangedSince(_Named):
    """A file overwritten in place: there when it was written at or after a time.

    The time is when the file's place says it was last written: a local
    file's modification time, an http(s) server's ``Last-Modified``. A newer
    time shows that the file was written, not that its content changed: the
    record keeps each delivery's data version, so a copy of the same bytes
    can be told from new content.

    Example:
        ```python
        securities = qa.sources.File("/landing/securities.csv")
        qa.Delivery(
            availability=qa.delivery.FileChangedSince(scheduled_at, file_date=run_date)
        )
        ```
    """

    kind: ClassVar[str] = "file_changed_since"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"file"})

    def __init__(self, since: datetime, **values: Scalar) -> None:
        """Declares the time the file must have been written at or after.

        Args:
            since: A timezone-aware time, such as the scheduler's.
            **values: The values the delivery is for, such as
                ``file_date=run_date``.

        Raises:
            TypeError: If ``since`` is not a datetime, or a value is None or
                not a value a column can hold.
            ValueError: If ``since`` has no time zone.
        """
        if not isinstance(since, datetime):
            raise TypeError(f"since must be a datetime, got {type(since).__name__}")
        if since.utcoffset() is None:
            raise ValueError("since must be timezone-aware, such as datetime.now(UTC)")
        super().__init__(**values)
        self._since = since

    @property
    def since(self) -> datetime:
        """The time the file must have been written at or after."""
        return self._since

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> was last written at or after <since>"``."""
        return f"{dataset} was last written at or after {self._since.isoformat()}"

    def judge(self, looked: Looked) -> Finding | None:
        """Not there unless the file was last written at or after ``since``.

        Raises:
            SourceError: If the file's place does not say when it was written,
                so that it cannot be decided.
        """
        if not looked.there:
            return looked.finding
        times = [item.modified_at for item in looked.found]
        if any(moment is None for moment in times):
            raise SourceError(
                f"{looked.looked_in}: the file's place does not say when it was "
                "last written, so FileChangedSince cannot decide",
                error_type=ErrorType.NOT_SUPPORTED,
                helps="Use qa.delivery.File(), or a place that keeps the time.",
            )
        written = min(moment for moment in times if moment is not None)
        if written < self._since:
            return Finding(
                "file_too_old",
                f"last written {written.isoformat()}, before {self._since.isoformat()}",
                {"modified_at": written.isoformat(), "since": self._since.isoformat()},
            )
        return None

    def _arguments(self) -> list[str]:
        return [repr(self._since), *super()._arguments()]

    def _identity(self) -> tuple[object, ...]:
        return (self._since, *super()._identity())


class Folder(_Named):
    """The delivery is a folder of files: there when it holds files.

    Example:
        ```python
        qa.Delivery(availability=qa.delivery.Folder(file_date=run_date))
        ```
    """

    kind: ClassVar[str] = "folder"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"folder"})

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> has files"``."""
        return f"{dataset} has files"


class FilePartition(_Partition):
    """Files named for column values, such as a folder per day: there when they are.

    The source's layout says how names hold the values, such as
    ``file_date=2026-11-12/`` or ``prices_20261112.csv``. The run reads only
    those files, and their rows have the values as columns.

    Example:
        ```python
        holdings = qa.sources.Folder(
            "s3://lake/raw/holdings/",
            format=qa.formats.Parquet(),
            layout=qa.layouts.Hive(file_date=pa.date32()),
        )
        qa.Delivery(availability=qa.delivery.FilePartition(file_date=run_date))
        ```
    """

    kind: ClassVar[str] = "file_partition"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"folder"})

    def check(self, dataset: Dataset) -> None:
        """Refuses a source that is not a folder, or values its layout lacks.

        Raises:
            SuiteDefinitionError: If the adapter does not apply, or the
                layout has no column of a value's name or type.
        """
        super().check(dataset)
        columns: Mapping[str, pa.DataType] = (
            dataset.partition_columns if isinstance(dataset, Partitioned) else {}
        )
        unknown = sorted(set(self._values) - set(columns))
        if unknown:
            has = ", ".join(columns) or "none"
            raise SuiteDefinitionError(
                f"delivery: FilePartition names {', '.join(unknown)}, which the "
                f"layout of {dataset.name!r} does not have; its columns: {has}"
            )
        for name, value in self._values.items():
            try:
                pa.scalar(value, type=columns[name])
            except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError, ValueError):
                raise SuiteDefinitionError(
                    f"delivery: FilePartition {name}={value!r} is not a value of "
                    f"{name}'s type in the layout, {columns[name]}"
                ) from None

    def source(self, dataset: Dataset) -> Dataset:
        """Returns the part of the folder named for the values."""
        if not isinstance(dataset, Partitioned):
            raise TypeError(f"{dataset.name!r} has no partitions")  # Refused by check.
        return dataset.partition(self._values)

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> has files where <values>"``."""
        return f"{dataset} has files where {self._words()}"


class Table(_Named):
    """The delivery is a table: there when the table exists.

    A table refreshed in place has no time that every engine keeps with the
    same meaning, so this adapter says only that it exists.

    Example:
        ```python
        qa.Delivery(availability=qa.delivery.Table(load_date=run_date))
        ```
    """

    kind: ClassVar[str] = "table"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"table"})

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> is there"``."""
        return f"{dataset} is there"


class TablePartition(_Partition):
    """Rows of a table with column values, such as a day's: there when any is.

    The run reads only those rows, where the engine can, and every check
    sees only them. It is decided as a condition, the same on every engine.

    Example:
        ```python
        trades = qa.sources.SQLServer(...).table("trades")
        qa.Delivery(availability=qa.delivery.TablePartition(file_date=run_date))
        ```
    """

    kind: ClassVar[str] = "table_partition"
    applies_to: ClassVar[frozenset[DeliveryKind]] = frozenset({"table"})
    # A table's version and last write are the whole table's, not the rows'.
    whole_source: ClassVar[bool] = False

    def statement(self, dataset: str) -> str:
        """Returns ``"<dataset> has rows where <values>"``."""
        return f"{dataset} has rows where {self._words()}"

    def judge_rows(self, rows: int) -> Finding | None:
        """Not there if no row has the values."""
        if rows:
            return None
        return Finding("rows_missing", f"no rows where {self._words()}")
