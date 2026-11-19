import json
from pathlib import Path
from unittest.mock import patch

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as sf
from support.spark import spark_session as spark_session

import quollara as qa
from quollara.core import ir
from quollara.core.record import read
from quollara.core.result import SnapshotInfo
from quollara.runtimes.spark import SparkRuntime


class TestFingerprintSnapshot:
    def test_fixed_value_encodings_on_the_engine(
        self, spark_session: SparkSession
    ) -> None:
        from quollara.sources.spark._fingerprint import _encode

        # Each expected byte string is a literal format vector, independent of Spark.
        cases = json.loads(
            Path(__file__).with_name("fingerprint_vectors.json").read_text()
        )
        for start in range(0, len(cases), 6):
            batch = cases[start : start + 6]
            frame = spark_session.range(1).select(
                *(sf.expr(v["sql"]).alias(f"v{i}") for i, v in enumerate(batch))
            )
            actual = frame.select(
                *(_encode(frame[f.name], f.dataType) for f in frame.schema)
            ).collect()[0]
            for item, raw in zip(batch, actual, strict=True):
                assert raw.hex() == item["hex"], item["case"]

    def test_only_the_suite_selection_changes_the_persisted_digest(
        self, spark_session: SparkSession
    ) -> None:
        golden = "32d2a8cdd0bccfac581687d2ee06b12440699c16a6735ab3a68a634273d43add"
        check = qa.rules.NotNull("id", where=ir.col("id").eq(1))

        def run(frame: DataFrame) -> SnapshotInfo:
            suite = qa.Suite(
                "orders",
                dataset=qa.sources.SparkDataFrame(frame, fingerprint_rows=True),
                checks=[check],
                where=ir.col("id").lt(10),
            )
            result = qa.run(
                suite, runtime=SparkRuntime(), failing_rows=qa.FailingRows(limit=1)
            )
            assert result.status is qa.Status.PASSED
            doc = json.loads(qa.report.to_json(result))
            snapshot = read(doc).snapshot
            assert snapshot is not None
            assert snapshot.fingerprint_kind is qa.FingerprintKind.SPARK_ROWS_V1
            assert snapshot.fingerprint_covers is qa.FingerprintCovers.ROWS_READ
            assert snapshot.fingerprint is not None
            assert snapshot.fingerprint in qa.report.to_html(doc)
            return snapshot

        rows = [(1, 12), (2, None), (2, None), (11, 99)]

        def frame(data: list[tuple[int, int | None]]) -> DataFrame:
            return spark_session.createDataFrame(data, "id int, `i.d` int")

        assert run(frame(rows)).fingerprint == golden
        reordered = (
            frame([(11, 88), *reversed(rows[:3])]).select("`i.d`", "id").repartition(3)
        )
        assert run(reordered).fingerprint == golden
        assert run(frame([*rows[:2], rows[-1]])).fingerprint != golden
        assert run(frame([(1, 13), *rows[1:]])).fingerprint != golden

    def test_equal_nested_values_share_a_digest_across_schemas_and_orderings(
        self, spark_session: SparkSession
    ) -> None:
        def digest(expression: str) -> str:
            frame = spark_session.sql(f"SELECT {expression} AS value")
            with qa.sources.SparkDataFrame(
                frame, fingerprint_rows=True
            ).open_sql() as held:
                assert held.snapshot.fingerprint is not None
                return held.snapshot.fingerprint

        base = "named_struct('m', map('a', 1, 'b', 2), 'a', array(1, 2), 'f', 0D)"
        equivalent = (
            "named_struct('f', -0D, 'a', array(1, try_cast('2' as int)), "
            "'m', map('b', 2, 'a', 1))"
        )
        original = digest(base)
        assert digest(equivalent) == original
        assert digest(base.replace("array(1, 2)", "array(2, 1)")) != original
        assert digest(base.replace("0D", "cast(0 as float)")) != original
        assert digest(base.replace("'f'", "'renamed'")) != original

    @pytest.mark.parametrize(
        ("row_count", "with_column", "golden"),
        [
            (
                0,
                True,
                "01d4cb533f2d56565431561f3a4e10575b858a2e8c9b1cce7b3860a74dd74815",
            ),
            (
                0,
                False,
                "8eb2880720744dd68aaf850967a9fa8ef18dbef1c13c18e2f0bd2eaca971a904",
            ),
            (
                2,
                False,
                "82686dcce4847a1e8ab82677ac5000ef8fba52704eb06d1e333147532d304e9a",
            ),
        ],
    )
    def test_empty_inputs_keep_their_schema_and_row_count(
        self,
        spark_session: SparkSession,
        row_count: int,
        with_column: bool,
        golden: str,
    ) -> None:
        frame = spark_session.range(row_count)
        frame = frame.selectExpr("int(id) AS id") if with_column else frame.select()
        with qa.sources.SparkDataFrame(frame, fingerprint_rows=True).open_sql() as held:
            assert held.snapshot.fingerprint == golden

    @pytest.mark.parametrize(
        "expression",
        ["parse_json('1')", "INTERVAL 1 MONTH", "collate('a', 'UTF8_LCASE')"],
    )
    def test_unsupported_column_explains_absence_once_and_preserves_checks(
        self, spark_session: SparkSession, expression: str
    ) -> None:
        frame = spark_session.sql(f"SELECT 42 AS id, {expression} AS payload")
        good, bad = qa.rules.NotNull("id"), qa.rules.NotNull("payload")
        source = qa.sources.SparkDataFrame(frame, fingerprint_rows=True)
        result = qa.run(
            qa.Suite("orders", dataset=source, checks=[good, bad]),
            runtime=SparkRuntime(),
        )
        assert result.check(good).status is qa.Status.PASSED
        assert result.check(bad).status is qa.Status.ERROR
        only_good = qa.run(
            qa.Suite("orders", dataset=source, checks=[good]), runtime=SparkRuntime()
        )
        assert only_good.status is qa.Status.PASSED
        doc = json.loads(qa.report.to_json(only_good))
        snapshot = read(doc).snapshot
        assert snapshot is not None
        assert (
            snapshot.fingerprint_kind,
            snapshot.fingerprint,
            snapshot.fingerprint_covers,
        ) == (None, None, None)
        reason = snapshot.details["fingerprint_unavailable_reason"]
        assert "payload" in reason
        assert qa.report.to_text(doc, width=220).count(reason) == 1

    def test_failed_optional_action_keeps_the_checkpoint_and_sanitizes_the_reason(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.range(3)
        check = qa.rules.NotNull("id")

        def run(enabled: bool) -> SnapshotInfo:
            source = qa.sources.SparkDataFrame(frame, fingerprint_rows=enabled)
            result = qa.run(
                qa.Suite("orders", dataset=source, checks=[check]),
                runtime=SparkRuntime(),
            )
            assert result.check(check).passing == 3
            assert result.snapshot is not None
            return result.snapshot

        with patch(
            "quollara.sources.spark._fingerprint._digest",
            autospec=True,
            side_effect=RuntimeError("sensitive data"),
        ) as mock_digest:
            assert "fingerprint_unavailable_reason" not in run(False).details
            mock_digest.assert_not_called()
            snapshot = run(True)
        assert snapshot.fingerprint is None
        reason = snapshot.details["fingerprint_unavailable_reason"]
        assert "RuntimeError" in reason
        assert "sensitive data" not in reason
