"""A lazy native DataFrame handle; Spark owns storage and execution."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require

if TYPE_CHECKING:
    from pyspark.sql import DataFrame


class SparkDataFrame:
    """Checks a batch DataFrame in its existing classic Spark 4.0 application.

    The caller creates and owns the DataFrame and SparkSession, including all
    readers, connector libraries, credentials, and storage configuration.
    Creating this handle runs no Spark action. Each run materializes the frame
    once in Spark, retains that read through evidence export, and releases it.
    Neither input rows nor their partitions pass through Python for checking.
    """

    def __init__(
        self,
        frame: DataFrame,
        *,
        name: str = "Spark DataFrame",
        order_by: Sequence[str] = (),
        fingerprint_rows: bool = False,
    ) -> None:
        """Describes an existing DataFrame without executing its plan.

        Args:
            frame: A batch DataFrame from a caller-owned classic SparkSession.
            name: Human-readable dataset name in results and reports.
            order_by: Columns defining evidence order. A unique key makes
                samples reproducible; ties have unspecified relative order.
                Without ordering, identity is stable within one run only.
            fingerprint_rows: Compute a content fingerprint of the rows selected
                by the suite. Adds one Spark aggregation when the schema supports it.

        Raises:
            MissingDependencyError: If PySpark is not installed.
            ValueError: If the name or an ordering column is empty.
            TypeError: If ``order_by`` is a string or ``fingerprint_rows``
                is not a bool.
        """
        require("pyspark", "spark", "Spark DataFrames")
        if not isinstance(fingerprint_rows, bool):
            raise TypeError("fingerprint_rows must be a bool")
        if not name:
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(order_by)
        if any(not isinstance(column, str) or not column for column in order):
            raise ValueError("order_by must hold non-empty column names")
        self.frame = frame
        self.name = name
        self.order_by = order
        self.fingerprint_rows = fingerprint_rows

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A table: ``qa.delivery.Table()`` or ``TablePartition()`` finds it."""
        return "table"

    @property
    def dialect(self) -> str:
        """The native relation capability, available without execution."""
        return "spark"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Holds one Spark-native materialized read until the context exits.

        The read uses a disk-backed local checkpoint, with its original
        lineage removed. Loss of checkpoint blocks fails the run; it cannot
        silently recompute a changed input. Acquisition inherits the input
        source's consistency and is not a transactional read of arbitrary
        external systems. Temporary views, tags, and checkpoint blocks are
        released; the caller's session and cached inputs remain owned by them.

        Args:
            where: Makes the condition that selects the rows to read. The
                frame is filtered before the checkpoint, which then holds
                only those rows.

        Returns:
            A context acquiring the read on entry and releasing it on exit.

        Raises:
            SourceError: On entry, if Spark is missing or the frame cannot be
                acquired, is streaming, or uses Spark Connect.
            ExecutionError: On exit, if releasing the read fails.
        """
        from quollara.sources.spark._session import open_frame

        return open_frame(self, where)
