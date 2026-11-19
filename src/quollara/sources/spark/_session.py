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

from quollara.core import engine_jobs
from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
)
from quollara.core.result import Consistency, SnapshotInfo, SourceKind
from quollara.core.sql import (
    SqlInvalidValues,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
    unused_identifier,
)
from quollara.sources._engine import UNMAPPED, Meaning, engine_error
from quollara.sources.spark._schema import declared_schema

if TYPE_CHECKING:
    from pyspark import SparkContext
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


# What Spark's error conditions mean. Any UNSUPPORTED_FEATURE condition is a
# feature this Spark cannot run.
_CONDITIONS = {
    "TABLE_OR_VIEW_NOT_FOUND": Meaning(ErrorType.NOT_FOUND),
    "PATH_NOT_FOUND": Meaning(ErrorType.NOT_FOUND),
    "FAILED_READ_FILE.FILE_NOT_EXIST": Meaning(
        ErrorType.NOT_FOUND,
        "could not find a file the DataFrame reads",
        "Recreate the DataFrame from the files as they are now.",
    ),
    "INSUFFICIENT_PERMISSIONS": Meaning(ErrorType.PERMISSION_DENIED),
}
_UNSUPPORTED = Meaning(ErrorType.NOT_SUPPORTED)


def _condition(exc: BaseException) -> tuple[str | None, str | None]:
    """A Spark error's condition and SQLSTATE, from Python's or the JVM's error."""
    from pyspark.errors import PySparkException

    if isinstance(exc, PySparkException):
        return exc.getCondition(), exc.getSqlState()
    # A failure inside a Spark job can reach Python as py4j's error, which
    # holds the JVM's exception. Spark's own exceptions there have a
    # condition; any other has none, and asking fails.
    java = getattr(exc, "java_exception", None)
    if java is None:
        return None, None
    try:
        return java.getCondition(), java.getSqlState()
    except Exception:
        return None, None


def _failure(
    exc: BaseException, error: type[QuollaraError] = ExecutionError
) -> QuollaraError:
    """Says what went wrong in Spark, by its condition; never its message."""
    from pyspark.errors import PythonException

    condition, state = _condition(exc)
    if condition is not None:
        meaning = _CONDITIONS.get(condition) or (
            _UNSUPPORTED if condition.startswith("UNSUPPORTED_FEATURE") else UNMAPPED
        )
    elif isinstance(exc, PythonException):
        meaning = Meaning(None, "could not run the DataFrame's Python code")
    else:
        meaning = UNMAPPED
    details = {"sqlstate": state} if state else None
    return engine_error("Spark", condition, meaning, exc, error=error, details=details)


class _Jobs:
    """The Spark jobs of the run in progress, found by the tag it puts on them.

    Spark tags every job started from this thread while the tag is set,
    beside the caller's own tags and job group. Outside a run, nothing is
    tagged or recorded.
    """

    def __init__(self, context: SparkContext) -> None:
        self.context = context
        run_id = engine_jobs.run_id()
        self.tag = None if run_id is None else f"quollara-run-{run_id}"
        self.recorded: set[int] = set()
        if self.tag is not None:
            context.addJobTag(self.tag)

    def record(self) -> None:
        """Records the run's jobs that Spark started since the last call."""
        if self.tag is None:
            return
        # PySpark's own tracker finds jobs by group only; the JVM's by tag.
        tracker = self.context._jsc.sc().statusTracker()
        for job in sorted(tracker.getJobIdsForTag(self.tag)):
            if job not in self.recorded:
                self.recorded.add(job)
                engine_jobs.sent(str(job))

    def close(self) -> None:
        """Records the last jobs, and takes the tag off this thread."""
        if self.tag is not None:
            try:
                self.record()
            finally:
                self.context.removeJobTag(self.tag)


class _Relation:
    def __init__(
        self,
        session: SparkSession,
        table: str,
        order: tuple[str, ...],
        schema: pa.Schema,
        snapshot: SnapshotInfo,
        jobs: _Jobs,
    ) -> None:
        self.session = session
        self.jobs = jobs
        self.source = SqlQuery(_quote(table))
        self.order = order
        self.schema = schema
        self.snapshot = snapshot
        # Spark holds every value as its column's type.
        self.invalid_values: dict[str, SqlInvalidValues] = {}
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
            # It fails only the checks this query computes.
            raise _failure(exc, SqlQueryError) from exc
        except Exception as exc:
            raise _failure(exc) from exc
        finally:
            # A failed query's jobs are the run's work too.
            self.jobs.record()

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        table = self._execute(query)
        try:
            return table.to_pylist()
        except (OverflowError, ValueError, pa.ArrowException) as exc:
            raise SqlQueryError(
                f"a Spark result cannot be represented in Python "
                f"({type(exc).__name__})",
                error_type=ErrorType.NOT_SUPPORTED,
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
    relation = session = blocks = jobs = None
    shared_created = False
    try:
        try:
            if not isinstance(frame, DataFrame):
                raise SourceError(
                    "SparkDataFrame requires a classic PySpark DataFrame; "
                    "Spark Connect is not supported",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            if frame.isStreaming:
                raise SourceError(
                    "SparkDataFrame requires a batch DataFrame; "
                    "streaming is not supported",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            owner = frame.sparkSession
            if not owner.version.startswith("4.0."):
                raise SourceError(
                    "SparkDataFrame needs Apache Spark 4.0; "
                    f"this session runs Spark {owner.version}",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            jobs = _Jobs(owner.sparkContext)
            schema = declared_schema(frame.schema.jsonValue())
            if len(set(schema.names)) != len(schema.names):
                raise SourceError(
                    "SparkDataFrame requires unique column names",
                    error_type=ErrorType.INVALID_DEFINITION,
                )
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(
                    f"order_by columns not found: {sorted(unknown)}",
                    error_type=ErrorType.NOT_FOUND,
                )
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
            jobs.record()
            data_as_of = datetime.now(UTC)
            held.createOrReplaceTempView(name)
            owner.catalog.dropGlobalTempView(shared)
            shared_created = False
            snapshot = SnapshotInfo(
                source=f"spark://{owner.sparkContext.applicationId}/{dataset.name}",
                source_kind=SourceKind.DATAFRAME,
                taken_at=datetime.now(UTC),
                data_as_of=data_as_of,
                consistency=Consistency.CHECKPOINT,
                engine_version=owner.version,
                details={
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                    "application_id": owner.sparkContext.applicationId,
                    "spark_ui": owner.sparkContext.uiWebUrl or "disabled",
                },
            )
            if dataset.fingerprint_rows:
                from quollara.sources.spark._fingerprint import fingerprint_snapshot

                snapshot = fingerprint_snapshot(snapshot, held, schema, row_id)
                jobs.record()
            order = (*dataset.order_by, row_id)
            relation = _Relation(session, name, order, schema, snapshot, jobs)
        except SourceError:
            raise
        except Exception as exc:
            raise _failure(exc, SourceError) from exc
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
                try:
                    if blocks is not None:
                        blocks.unpersist(True)
                finally:
                    if jobs is not None:
                        jobs.close()
        except Exception as exc:
            if not failed:
                raise ExecutionError(
                    "Spark could not drop its views or cached copy"
                ) from exc
