from pathlib import Path
from typing import Any

import pyarrow as pa
import pyspark
import pytest
from pyspark.sql import SparkSession
from support.spark import spark_session as spark_session

from quollara.core.errors import ExecutionError, SourceError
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
            assert relation.snapshot.details["spark_version"] == owner.version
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

    def test_analysis_failure_does_not_break_the_held_read(
        self, spark_session: SparkSession
    ) -> None:
        with SparkDataFrame(spark_session.range(1)).open_sql() as relation:
            with pytest.raises(SqlQueryError, match="rejected"):
                relation.query(SqlQuery("SELECT nonexistent"))
            assert relation.query(SqlQuery("SELECT 7 AS value")) == [{"value": 7}]

    def test_rejects_wrong_input_and_streaming_before_a_job(
        self, spark_session: SparkSession
    ) -> None:
        invalid: Any = object()
        for frame, reason in [
            (invalid, "classic"),
            (spark_session.readStream.format("rate").load(), "batch"),
        ]:
            with (
                pytest.raises(SourceError, match=reason),
                SparkDataFrame(frame).open_sql(),
            ):
                pytest.fail("unsupported input was accepted")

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

    def test_unknown_order_column_is_a_source_error(
        self, spark_session: SparkSession
    ) -> None:
        with (
            pytest.raises(SourceError, match="order_by columns not found"),
            SparkDataFrame(spark_session.range(1), order_by=["missing"]).open_sql(),
        ):
            pytest.fail("invalid ordering was accepted")

    def test_ambiguous_duplicate_names_fail_at_acquisition(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.sql("SELECT 1 AS duplicate, 2 AS duplicate")
        with (
            pytest.raises(SourceError, match="unique column names"),
            SparkDataFrame(frame).open_sql(),
        ):
            pytest.fail("ambiguous columns were accepted")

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
