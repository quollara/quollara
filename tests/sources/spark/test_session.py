import shutil
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyspark
import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as sf
from pyspark.sql.types import StringType
from support.spark import spark_session as spark_session

from quollara.core import engine_jobs
from quollara.core.errors import ErrorType, ExecutionError, SourceError
from quollara.core.result import Consistency, SourceKind, Step
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources import SparkDataFrame


class TestOpenFrame:
    def test_read_is_held_after_input_changes_and_owned_resources_are_released(
        self, spark_session: SparkSession, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.json"
        path.write_text('{"id":1}\n{"id":2}\n')
        owner = spark_session.newSession()
        owner.conf.set("spark.sql.session.timeZone", "America/Toronto")
        owner.conf.set("spark.sql.caseSensitive", "false")
        frame = owner.read.schema("id long").json(str(path))
        cached = owner.range(3).cache()
        assert cached.count() == 3
        with SparkDataFrame(
            frame, name="orders", order_by=["id"]
        ).open_sql() as relation:
            path.write_text('{"id":9}\n')
            read = relation.source.text
            assert relation.query(SqlQuery(f"SELECT id FROM {read} ORDER BY id")) == [
                {"id": 1},
                {"id": 2},
            ]
            assert relation.order[0] == "id"
            snapshot = relation.snapshot
            assert snapshot.engine_version == owner.version
            assert snapshot.kind is SourceKind.DATAFRAME
            assert snapshot.consistency is Consistency.CHECKPOINT
            assert snapshot.data_as_of is not None
            assert snapshot.taken_at is not None
            assert snapshot.data_as_of <= snapshot.taken_at
            assert snapshot.fingerprint_kind is None
            assert snapshot.fingerprint is None
            assert snapshot.fingerprint_covers is None
            assert set(snapshot.details) == {"ordering", "application_id", "spark_ui"}
            assert relation.schema == pa.schema([pa.field("id", pa.int64())])
            assert owner.conf.get("spark.sql.session.timeZone") == "America/Toronto"
            assert owner.conf.get("spark.sql.caseSensitive") == "false"
        assert cached.is_cached
        assert cached.count() == 3
        cached.unpersist()
        assert owner.range(2).count() == 2
        assert not any(
            t.name.startswith("_quollara_")
            for t in owner.catalog.listTables("global_temp")
        )
        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT 1"))

    def test_checkpoint_blocks_are_released_after_success_and_failure(
        self, spark_session: SparkSession
    ) -> None:
        # This is a resource-ownership contract: DataFrame.unpersist alone
        # does not release the internal checkpoint RDD on classic Spark 4.0.
        context = spark_session.sparkContext
        before = context._jsc.sc().getPersistentRDDs().size()
        source = SparkDataFrame(spark_session.range(4))
        for fail in (False, True):
            try:
                with source.open_sql():
                    assert context._jsc.sc().getPersistentRDDs().size() == before + 1
                    if fail:
                        raise RuntimeError("test body")
            except RuntimeError:
                assert fail
            assert context._jsc.sc().getPersistentRDDs().size() == before

    def test_the_runs_jobs_carry_its_tag_and_are_recorded_by_step(
        self, spark_session: SparkSession
    ) -> None:
        context = spark_session.sparkContext
        context.addJobTag("callers-tag")
        context.setJobGroup("callers-group", "the caller's own")
        try:
            source = SparkDataFrame(spark_session.range(4))
            with engine_jobs.recording("run-1") as log, source.open_sql() as relation:
                assert "quollara-run-run-1" in set(context.getJobTags())
                read = relation.source.text
                log.step = Step.COMPUTE
                relation.query(SqlQuery(f"SELECT count(*) AS n FROM {read}"))
                log.step = Step.LOAD_FAILING_ROWS
                relation.fetch(SqlQuery(f"SELECT * FROM {read}"))
            # The caller's own tag and group are as they were.
            assert set(context.getJobTags()) == {"callers-tag"}
            assert context.getLocalProperty("spark.jobGroup.id") == "callers-group"
        finally:
            context.removeJobTag("callers-tag")
            context.setLocalProperty("spark.jobGroup.id", None)  # type: ignore[arg-type]

        tracker = context._jsc.sc().statusTracker()
        tagged = sorted(tracker.getJobIdsForTag("quollara-run-run-1"))
        assert [job.job_id for job in log.jobs] == [str(job) for job in tagged]
        steps = [job.step for job in log.jobs]
        assert steps == sorted(steps, key=list(Step).index)
        assert {Step.READ, Step.COMPUTE, Step.LOAD_FAILING_ROWS} <= set(steps)

    def test_a_query_that_fails_records_its_jobs(
        self, spark_session: SparkSession
    ) -> None:
        source = SparkDataFrame(spark_session.range(1))
        with engine_jobs.recording("run-2") as log, source.open_sql() as relation:
            read = len(log.jobs)
            with pytest.raises(ExecutionError):
                relation.query(SqlQuery("SELECT raise_error('secret value')"))
            assert len(log.jobs) > read

    def test_outside_a_run_no_job_is_tagged(self, spark_session: SparkSession) -> None:
        context = spark_session.sparkContext
        with SparkDataFrame(spark_session.range(1)).open_sql() as relation:
            tags = set(context.getJobTags())
            assert not any(tag.startswith("quollara-run-") for tag in tags)
            relation.query(SqlQuery("SELECT 1 AS n"))

    def test_analysis_failure_does_not_break_the_held_read(
        self, spark_session: SparkSession
    ) -> None:
        with SparkDataFrame(spark_session.range(1)).open_sql() as relation:
            with pytest.raises(SqlQueryError) as excinfo:
                relation.query(SqlQuery("SELECT nonexistent"))
            assert relation.query(SqlQuery("SELECT 7 AS value")) == [{"value": 7}]
        condition = "UNRESOLVED_COLUMN.WITHOUT_SUGGESTION"
        assert str(excinfo.value) == f"Spark reported {condition}"
        assert excinfo.value.engine_code == condition
        assert excinfo.value.details == {"sqlstate": "42703"}

    def test_a_failed_job_is_typed_by_its_condition_without_sparks_text(
        self, spark_session: SparkSession
    ) -> None:
        with (
            SparkDataFrame(spark_session.range(1)).open_sql() as relation,
            pytest.raises(ExecutionError) as excinfo,
        ):
            relation.query(SqlQuery("SELECT raise_error('secret value')"))

        error = excinfo.value
        assert not isinstance(error, SqlQueryError)
        assert str(error) == "Spark reported USER_RAISED_EXCEPTION"
        assert (error.error_type, error.engine_code, error.details) == (
            None,
            "USER_RAISED_EXCEPTION",
            {"sqlstate": "P0001"},
        )

    def test_input_files_gone_are_not_found_with_sparks_condition(
        self, spark_session: SparkSession, tmp_path: Path
    ) -> None:
        folder = tmp_path / "rows.parquet"
        spark_session.range(3).write.parquet(str(folder))
        frame = spark_session.read.parquet(str(folder))
        shutil.rmtree(folder)

        with pytest.raises(SourceError) as excinfo, SparkDataFrame(frame).open_sql():
            pytest.fail("a frame whose files are gone was read")

        error = excinfo.value
        assert str(error) == (
            "Spark could not find a file the DataFrame reads "
            "(FAILED_READ_FILE.FILE_NOT_EXIST)"
        )
        assert (error.error_type, error.engine_code, error.details) == (
            ErrorType.NOT_FOUND,
            "FAILED_READ_FILE.FILE_NOT_EXIST",
            {"sqlstate": "KD001"},
        )
        assert error.helps == "Recreate the DataFrame from the files as they are now."

    def test_the_frames_own_python_code_failing_is_named_without_its_text(
        self, spark_session: SparkSession
    ) -> None:
        @sf.udf(StringType())
        def code(value: int) -> str:
            raise ValueError(f"customer {value} has no code")

        frame = spark_session.range(2).withColumn("code", code("id"))

        with pytest.raises(SourceError) as excinfo, SparkDataFrame(frame).open_sql():
            pytest.fail("a frame whose code fails was read")

        assert str(excinfo.value) == (
            "Spark could not run the DataFrame's Python code (PythonException)"
        )
        assert excinfo.value.error_type is None

    def test_rejects_wrong_input_and_streaming_before_a_job(
        self, spark_session: SparkSession
    ) -> None:
        invalid: Any = object()
        for frame, reason in [
            (invalid, "classic"),
            (spark_session.readStream.format("rate").load(), "batch"),
        ]:
            with (
                pytest.raises(SourceError, match=reason) as excinfo,
                SparkDataFrame(frame).open_sql(),
            ):
                pytest.fail("unsupported input was accepted")
            assert excinfo.value.error_type == ErrorType.NOT_SUPPORTED

    def test_pyspark_other_than_4_0_is_refused_by_its_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pyspark, "__version__", "3.5.1")
        frame: Any = object()
        with pytest.raises(SourceError) as excinfo, SparkDataFrame(frame).open_sql():
            pytest.fail("an unsupported PySpark was accepted")
        assert str(excinfo.value) == (
            "SparkDataFrame needs Apache Spark 4.0; this environment has PySpark 3.5.1"
        )

    def test_a_session_other_than_spark_4_0_is_refused_by_its_version(
        self, spark_session: SparkSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            type(spark_session), "version", property(lambda self: "4.1.0")
        )
        with (
            pytest.raises(SourceError) as excinfo,
            SparkDataFrame(spark_session.range(1)).open_sql(),
        ):
            pytest.fail("an unsupported Spark session was accepted")
        assert str(excinfo.value) == (
            "SparkDataFrame needs Apache Spark 4.0; this session runs Spark 4.1.0"
        )
        assert excinfo.value.error_type == ErrorType.NOT_SUPPORTED

    def test_unknown_order_column_is_a_source_error(
        self, spark_session: SparkSession
    ) -> None:
        with (
            pytest.raises(SourceError, match="order_by columns not found") as excinfo,
            SparkDataFrame(spark_session.range(1), order_by=["missing"]).open_sql(),
        ):
            pytest.fail("invalid ordering was accepted")
        assert excinfo.value.error_type == ErrorType.NOT_FOUND

    def test_ambiguous_duplicate_names_fail_at_acquisition(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.sql("SELECT 1 AS duplicate, 2 AS duplicate")
        with (
            pytest.raises(SourceError, match="unique column names") as excinfo,
            SparkDataFrame(frame).open_sql(),
        ):
            pytest.fail("ambiguous columns were accepted")
        assert excinfo.value.error_type == ErrorType.INVALID_DEFINITION

    def test_a_condition_selects_the_rows_the_checkpoint_holds(
        self, spark_session: SparkSession, tmp_path: Path
    ) -> None:
        path = tmp_path / "events.json"
        path.write_text('{"id":1}\n{"id":2}\n{"id":3}\n')
        frame = spark_session.read.schema("id long").json(str(path))
        above = SqlParameter("w0", 1, pa.int64())

        def where(schema: pa.Schema) -> SqlQuery:
            assert schema.names == ["id"]
            return SqlQuery("`id` > :w0", (above,))

        with SparkDataFrame(frame).open_sql(where) as relation:
            path.write_text('{"id":9}\n')
            assert relation.source.parameters == ()
            read = relation.source.text
            assert relation.query(SqlQuery(f"SELECT id FROM {read} ORDER BY id")) == [
                {"id": 2},
                {"id": 3},
            ]

    def test_a_condition_that_cannot_be_made_keeps_its_message(
        self, spark_session: SparkSession
    ) -> None:
        message = "where=: column 'day' not found"

        def where(schema: pa.Schema) -> SqlQuery:
            raise SourceError(message)

        with (
            pytest.raises(SourceError) as excinfo,
            SparkDataFrame(spark_session.range(1)).open_sql(where),
        ):
            pytest.fail("a read without its condition must not open")

        assert str(excinfo.value) == message
        assert not any(
            t.name.startswith("_quollara_")
            for t in spark_session.catalog.listTables("global_temp")
        )
