"""The classic PySpark boundary for stable reads, queries, and Arrow export."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pyarrow as pa

from quollara.core.errors import ExecutionError, SourceError
from quollara.core.result import SnapshotInfo
from quollara.core.sql import (
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
    unused_identifier,
)
from quollara.sources.spark._schema import declared_schema

if TYPE_CHECKING:
    from pyspark.sql import SparkSession

    from quollara.sources.spark._source import SparkDataFrame


def _quote(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _parameter(value: Any) -> Any:
    # Typed casts live in the dialect. Text transport avoids Python/JVM local
    # timezone conversion and preserves decimal written precision and scale.
    if isinstance(value, datetime):
        if value.utcoffset() is not None:
            value = value.astimezone(UTC)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


class _Relation:
    def __init__(
        self,
        session: SparkSession,
        table: str,
        order: tuple[str, ...],
        schema: pa.Schema,
        snapshot: SnapshotInfo,
    ) -> None:
        self.session = session
        self.source = SqlQuery(_quote(table))
        self.order = order
        self.schema = schema
        self.snapshot = snapshot
        self.active = True

    def _execute(self, query: SqlQuery) -> pa.Table:
        from pyspark.errors import (
            AnalysisException,
            ArithmeticException,
            ParseException,
        )

        if not self.active:
            raise ExecutionError("Spark read has been released")
        try:
            result = self.session.sql(
                query.text, args={p.name: _parameter(p.value) for p in query.parameters}
            )
            return result.toArrow()
        except (AnalysisException, ArithmeticException, ParseException) as exc:
            raise SqlQueryError(f"spark rejected expression: {exc}") from exc
        except Exception as exc:
            raise ExecutionError(f"spark job failed: {exc}") from exc

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        table = self._execute(query)
        try:
            return table.to_pylist()
        except (OverflowError, ValueError, pa.ArrowException) as exc:
            raise SqlQueryError(
                f"spark scalar cannot be represented in Python: {exc}"
            ) from exc

    def fetch(self, query: SqlQuery) -> pa.Table:
        unsupported = [
            field.name
            for field in self.schema
            if field.metadata and b"quollara:unsupported" in field.metadata
        ]
        if unsupported:
            raise ExecutionError(
                f"cannot export unsupported Spark logical types: {unsupported}"
            )
        return self._execute(query)


@contextmanager
def open_frame(
    dataset: SparkDataFrame, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Acquires one materialized DataFrame in a private SQL session.

    Args:
        dataset: Native input, name, and optional evidence ordering.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        A native relation whose data and row identities cannot be recomputed
        from the input lineage, holding only the rows the condition selects,
        if there is one.

    Raises:
        SourceError: If acquisition fails, the frame is unsupported, or the
            condition cannot be made.
        ExecutionError: If releasing owned resources fails.
    """
    try:
        import pyspark
    except ImportError as exc:
        raise SourceError(f"PySpark failed to load: {exc}") from exc
    # Checked before importing pyspark.sql.classic, which PySpark before 4.0
    # lacks, so a platform's older Spark is refused by its version.
    if not pyspark.__version__.startswith("4.0."):
        raise SourceError(
            "SparkDataFrame needs Apache Spark 4.0; "
            f"this environment has PySpark {pyspark.__version__}"
        )
    try:
        from pyspark import StorageLevel
        from pyspark.sql import functions as sf
        from pyspark.sql.classic.dataframe import DataFrame
    except ImportError as exc:
        raise SourceError(f"PySpark failed to load: {exc}") from exc

    frame = dataset.frame
    shared = f"_quollara_input_{uuid.uuid4().hex}"
    name = f"_quollara_read_{uuid.uuid4().hex}"
    relation = session = blocks = None
    shared_created = False
    try:
        try:
            if not isinstance(frame, DataFrame):
                raise ValueError(
                    "SparkDataFrame requires a classic PySpark DataFrame; "
                    "Spark Connect is not supported"
                )
            if frame.isStreaming:
                raise ValueError(
                    "SparkDataFrame requires a batch DataFrame; "
                    "streaming is not supported"
                )
            owner = frame.sparkSession
            if not owner.version.startswith("4.0."):
                raise ValueError(
                    "SparkDataFrame needs Apache Spark 4.0; "
                    f"this session runs Spark {owner.version}"
                )
            schema = declared_schema(frame.schema.jsonValue())
            if len(set(schema.names)) != len(schema.names):
                raise ValueError("SparkDataFrame requires unique column names")
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise ValueError(f"order_by columns not found: {sorted(unknown)}")
            condition = None if where is None else where(schema)
            row_id = unused_identifier("_quollara_row_id", schema.names)
            # A global temporary view transfers the analyzed native plan to a
            # private session without serializing rows or borrowing SQLConf.
            frame.createGlobalTempView(shared)
            shared_created = True
            session = owner.newSession()
            session.conf.set("spark.sql.session.timeZone", "UTC")
            session.conf.set("spark.sql.caseSensitive", "true")
            session.conf.set("spark.sql.ansi.enabled", "true")
            session.conf.set("spark.sql.decimalOperations.allowPrecisionLoss", "false")
            session.addTag(name)
            database = (
                owner.conf.get("spark.sql.globalTempDatabase", "global_temp")
                or "global_temp"
            )
            view = f"{_quote(database)}.{_quote(shared)}"
            if condition is None:
                read = session.table(view)
            else:
                # Filtered in this session, under its settings, before the
                # checkpoint holds the rows.
                read = session.sql(
                    f"SELECT * FROM {view} WHERE {condition.text}",
                    args={p.name: _parameter(p.value) for p in condition.parameters},
                )
            # Evidence is ordered by order_by when it is exported. The row id
            # only breaks ties, and gives Spark's windows the order they need.
            read = read.withColumn(row_id, sf.monotonically_increasing_id())
            held = read.localCheckpoint(
                eager=False, storageLevel=StorageLevel.MEMORY_AND_DISK
            )
            # Spark's DataFrame.unpersist only touches the SQL cache, not the
            # internal RDD created by localCheckpoint. Hold precisely that RDD
            # for release, including acquisition failures. This classic-only
            # bridge is deliberately isolated and tested against Spark 4.0.x.
            blocks = held._jdf.logicalPlan().rdd()
            held.count()
            held.createOrReplaceTempView(name)
            owner.catalog.dropGlobalTempView(shared)
            shared_created = False
            snapshot = SnapshotInfo(
                source=f"spark://{owner.sparkContext.applicationId}/{dataset.name}",
                taken_at=datetime.now(UTC),
                details={
                    "consistency": (
                        "materialized Spark local checkpoint; "
                        "input source consistency applies during acquisition"
                    ),
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                    "spark_version": owner.version,
                    "application_id": owner.sparkContext.applicationId,
                    "spark_ui": owner.sparkContext.uiWebUrl or "disabled",
                },
            )
            order = (*dataset.order_by, row_id)
            relation = _Relation(session, name, order, schema, snapshot)
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(str(exc)) from exc
        yield relation
    finally:
        failed = sys.exception() is not None
        if relation is not None:
            relation.active = False
        try:
            try:
                if session is not None:
                    session.removeTag(name)
                    session.catalog.dropTempView(name)
                if shared_created:
                    frame.sparkSession.catalog.dropGlobalTempView(shared)
            finally:
                if blocks is not None:
                    blocks.unpersist(True)
        except Exception as exc:
            if not failed:
                raise ExecutionError(
                    f"Spark could not drop its views or cached copy: {exc}"
                ) from exc
