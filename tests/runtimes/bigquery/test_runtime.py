import pyarrow as pa
import pytest
from support.datasets import CountingDataset
from support.sql import ScriptedDataset, ScriptedRelation

import quollara as qa
from quollara.core import ir
from quollara.core.errors import ExecutionError, ExportError, UnsupportedDatasetError
from quollara.core.runtime import Plan
from quollara.core.sql import SqlQueryError
from quollara.runtimes.bigquery import BigQueryRuntime


class TestBigQueryRuntime:
    def test_release_failure_preserves_completed_results(self) -> None:
        relation = ScriptedRelation(
            [
                [{"n": 2}],
                [{"value_0": 2, "errors_0": 0, "value_1": 0, "errors_1": 0}],
            ]
        )
        dataset = ScriptedDataset(relation)
        dataset.release_error = ExecutionError("could not release remote session")
        result = qa.run(
            qa.Suite("s", dataset=dataset, checks=[qa.rules.NotNull("n")]),
            runtime=BigQueryRuntime(),
        )
        assert result.status is qa.Status.ERROR
        assert result.checks[0].status is qa.Status.PASSED
        assert result.checks[0].observed == 1.0
        assert result.runtime_error == "could not release remote session"

    def test_snapshot_sources_are_refused_without_reading(self) -> None:
        dataset = CountingDataset({"n": [1]})
        with pytest.raises(UnsupportedDatasetError, match="native BigQuery"):
            BigQueryRuntime().bind(dataset)
        assert dataset.snapshots == 0

    def test_binding_is_lazy_and_releases_the_relation(self) -> None:
        relation = ScriptedRelation([[{"n": 2}], [{"value_0": 2, "errors_0": 0}]])
        binding = BigQueryRuntime().bind(ScriptedDataset(relation))
        assert relation.held is False
        with binding as execution:
            assert relation.held is True
            result = execution.compute(Plan({"rows": ir.row_count()}))
        assert relation.held is False
        assert result.values == {"rows": 2}

    def test_failed_batches_recover_unrelated_keys(self) -> None:
        relation = ScriptedRelation(
            [
                [{"n": 2}],
                SqlQueryError("bad regex"),
                [{"value_0": 2, "errors_0": 0}],
                SqlQueryError("bad regex"),
            ]
        )
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan(
                    {
                        "rows": ir.row_count(),
                        "bad": ir.count_where(ir.col("n").is_null()),
                    }
                )
            )
        assert result.values == {"rows": 2}
        assert result.errors == {"bad": "bad regex"}

    def test_scope_overflow_errors_only_its_own_keys(self) -> None:
        scope = (ir.col("n") + 1).gt(0)
        relation = ScriptedRelation(
            [[{"n": 2}], [{"value": 0, "errors": 1}], [{"value_0": 2, "errors_0": 0}]]
        )
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan(
                    {"scoped": ir.row_count(), "whole": ir.row_count()},
                    scopes={"scoped": scope},
                )
            )
        assert result.values == {"whole": 2}
        assert "where=:" in result.errors["scoped"]
        assert "signed Int64" in result.errors["scoped"]

    def test_expression_error_flags_prevent_partial_metrics(self) -> None:
        relation = ScriptedRelation(
            [[{"n": 2}], [{"value_0": 1, "errors_0": 1, "value_1": 2, "errors_1": 0}]]
        )
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan(
                    {
                        "bad": ir.count_where((ir.col("n") + 1).gt(0)),
                        "rows": ir.row_count(),
                    }
                )
            )
        assert result.values == {"rows": 2}
        assert "signed Int64" in result.errors["bad"]

    def test_zero_limit_still_validates_the_predicate(self) -> None:
        relation = ScriptedRelation([[{"n": 2}], [{"value_0": 1, "errors_0": 1}]])
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan(
                    {},
                    failing_rows={"bad": (ir.col("n") + 1).gt(0)},
                    failing_rows_limit=0,
                )
            )
        assert set(result.errors) == {"bad"}
        assert result.pending_rows is not None
        assert result.pending_rows.counts == {}

    def test_evidence_transfer_is_deferred_and_keeps_equal_rows(self) -> None:
        relation = ScriptedRelation(
            [
                [{"n": 2}],
                [{"value_0": 2, "errors_0": 0, "value_1": 2, "errors_1": 0}],
                [],
                [],
            ]
        )
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan({}, failing_rows={"a": ir.col("n").eq(1), "b": ir.col("n").gt(0)})
            )
            assert result.pending_rows is not None
            assert result.pending_rows.counts == {"a": 2, "b": 2}
            rows = result.pending_rows.materialize()
            assert rows.rows.to_pylist() == [{"n": 1}, {"n": 1}]
            assert rows.for_check("a").num_rows == 2
            assert rows.for_check("b").num_rows == 2
        with pytest.raises(ExportError, match="released"):
            result.pending_rows.materialize()

    def test_download_failure_preserves_successful_check_outcomes(self) -> None:
        relation = ScriptedRelation(
            [
                [{"n": 2}],
                [
                    {
                        "value_0": 2,
                        "errors_0": 0,
                        "value_1": 1,
                        "errors_1": 0,
                        "value_2": 1,
                        "errors_2": 0,
                    }
                ],
                [],
            ]
        )
        relation.fetch_error = ConnectionError("transport unavailable")
        suite = qa.Suite(
            "s",
            dataset=ScriptedDataset(relation),
            checks=[qa.rules.NotNull("n", mostly=0.5)],
        )
        result = qa.run(
            suite, runtime=BigQueryRuntime(), failing_rows=qa.export.Memory()
        )
        assert result.status is qa.Status.ERROR
        assert result.checks[0].status is qa.Status.PASSED
        assert result.checks[0].failing_count == 1
        assert result.checks[0].exported_rows is None
        assert result.failing_rows is not None
        assert "transport unavailable" in (result.failing_rows.error or "")

    def test_service_failure_is_a_run_failure(self) -> None:
        relation = ScriptedRelation([ExecutionError("service unavailable")])
        result = qa.run(
            qa.Suite(
                "s", dataset=ScriptedDataset(relation), checks=[qa.rules.NotNull("n")]
            ),
            runtime=BigQueryRuntime(),
        )
        assert result.checks[0].status is qa.Status.NOT_RUN
        assert result.runtime_error == "service unavailable"

    def test_overflow_diagnostic_resolves_bound_element_types(self) -> None:
        relation = ScriptedRelation(
            [
                [{"n": 2}],
                [{"value_0": 0, "errors_0": 1, "value_1": 2, "errors_1": 0}],
            ]
        )
        relation.schema = pa.schema([("x", pa.list_(pa.list_(pa.int64())))])
        predicate = ir.col("x").list_any(
            lambda outer: outer.list_all(lambda inner: (inner + inner).gt(0))
        )
        with BigQueryRuntime().bind(ScriptedDataset(relation)) as execution:
            result = execution.compute(
                Plan({"bad": ir.count_where(predicate), "good": ir.row_count()})
            )
        assert result.values == {"good": 2}
        assert result.errors == {
            "bad": "bigquery could not compute expression: "
            "add result does not fit signed Int64"
        }
