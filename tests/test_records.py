import json
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path
from types import MappingProxyType

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.definitions import BETWEEN_VERSION, between_definition, suite_version_of
from support.deliveries import delivered
from support.records import document

import quollara as qa
from quollara.core.dataset import Snapshot
from quollara.core.delivery import Availability, Looked
from quollara.core.errors import ErrorType, SourceError
from quollara.core.result import Found
from quollara.delivery import File, FilePartition, TablePartition
from quollara.layouts import Hive
from quollara.records import schema, to_tables, validate
from quollara.sources import Folder, InMemory


class TestSchema:
    def test_exposes_the_current_published_contract(self) -> None:
        assert schema()["properties"]["schema_version"]["const"] == 1
        assert schema()["required"] == [
            "schema_version",
            "run",
            "delivery",
            "checks",
            "warnings",
            "engine_jobs",
            "definitions",
        ]


class TestValidate:
    def test_accepts_a_saved_document_without_changing_it(self) -> None:
        saved = document()
        original = deepcopy(saved)
        validate(saved)
        assert saved == original

    def test_rejects_a_document_missing_a_required_field(self) -> None:
        saved = document()
        del saved["run"]["rows_read"]
        with pytest.raises(ValueError, match="required"):
            validate(saved)


class TestToTables:
    def test_deduplicates_definitions_across_runs_with_full_version_join_keys(
        self,
    ) -> None:
        first, second = document(), document()
        for row in (second["run"], *second["checks"], *second["warnings"]):
            row["run_id"] = "run-2"
        tables = to_tables([first, second])
        assert tables["check_results"]["check_version"].to_pylist() == [
            BETWEEN_VERSION,
            BETWEEN_VERSION,
        ]
        definitions = tables["check_definitions"]
        assert definitions.num_rows == 1
        row = definitions.to_pylist()[0]
        assert row["check_version"] == BETWEEN_VERSION
        assert row["rule_type"] == "between"
        assert row["revision"] == 1
        assert json.loads(row["definition"]) == between_definition()["definition"]
        assert all(not field.nullable for field in definitions.schema)
        assert definitions.schema.field("revision").type == pa.int64()

    def test_accepts_a_read_only_document_mapping(self) -> None:
        tables = to_tables([MappingProxyType(document())])
        assert tables["runs"]["run_id"].to_pylist() == ["run-1"]

    def test_preserves_check_and_warning_order_within_a_run(self) -> None:
        saved = document()
        saved["checks"].append(
            {**saved["checks"][0], "check_id": "second", "position": 1}
        )
        saved["run"]["suite_version"] = suite_version_of(
            [("between:quantity", BETWEEN_VERSION), ("second", BETWEEN_VERSION)]
        )
        saved["warnings"].append(
            {**saved["warnings"][0], "position": 1, "raised_by": "Second"}
        )
        tables = to_tables([saved])
        assert tables["check_results"]["check_id"].to_pylist() == [
            "between:quantity",
            "second",
        ]
        assert tables["check_results"]["position"].to_pylist() == [0, 1]
        assert tables["warnings"]["raised_by"].to_pylist() == ["File", "Second"]
        assert tables["warnings"]["position"].to_pylist() == [0, 1]

    def test_splits_records_with_join_keys_counts_and_order(self) -> None:
        first = document()
        second = document()
        for row in (second["run"], *second["checks"], *second["warnings"]):
            row["run_id"] = "run-2"
        tables = to_tables(iter([first, second]))

        assert set(tables) == {
            "runs",
            "deliveries",
            "check_results",
            "warnings",
            "engine_jobs",
            "check_definitions",
        }
        assert tables["runs"]["run_id"].to_pylist() == ["run-1", "run-2"]
        assert tables["check_results"]["run_id"].to_pylist() == ["run-1", "run-2"]
        assert tables["check_results"].select(
            ["passing", "failing", "skipped", "invalid"]
        ).to_pylist() == [
            {"passing": 1, "failing": 1, "skipped": 1, "invalid": 2},
            {"passing": 1, "failing": 1, "skipped": 1, "invalid": 2},
        ]
        assert tables["warnings"]["position"].to_pylist() == [0, 0]

    def test_preserves_timestamp_precision_and_mixed_error_details(self) -> None:
        saved = document()
        saved["warnings"][0]["details"].update(retry=False, elapsed=0.125, absent=None)
        tables = to_tables([saved])

        assert tables["runs"]["started_at"][0].as_py() == datetime(
            2026, 10, 30, 13, 0, 0, 123456, tzinfo=UTC
        )
        assert tables["runs"]["source_details"][0].as_py() == [
            ("format", "csv"),
            ("encoding", "utf-8"),
        ]
        details = json.loads(tables["warnings"]["details"][0].as_py())
        assert details == {
            "column": "quantity",
            "invalid": 2,
            "values": 5,
            "expected": "a valid int64",
            "retry": False,
            "elapsed": 0.125,
            "absent": None,
        }
        assert tables["check_results"]["observed"].to_pylist() == ["0.25"]
        assert tables["check_results"].schema.field("passing").type == pa.int64()
        assert not tables["runs"].schema.field("run_id").nullable

    @pytest.mark.parametrize("empty", [False, True])
    def test_declared_tables_survive_parquet_including_when_empty(
        self, tmp_path: Path, empty: bool
    ) -> None:
        tables = to_tables([] if empty else [document()])
        assert {name: table.num_columns for name, table in tables.items()} == {
            "runs": 26,
            "deliveries": 23,
            "check_results": 26,
            "warnings": 9,
            "engine_jobs": 4,
            "check_definitions": 4,
        }
        for name, table in tables.items():
            path = tmp_path / f"{name}.parquet"
            pq.write_table(table, path)
            restored = pq.read_table(path)
            assert restored.equals(table)
            assert restored.schema.metadata == {b"quollara.schema_version": b"1"}
            if name in ("runs", "check_results"):
                version = "suite_version" if name == "runs" else "check_version"
                assert not restored.schema.field(version).nullable
                assert restored[version].null_count == 0

    def test_a_slice_is_json_text_with_sorted_keys(self) -> None:
        sliced = document()
        for row in (sliced["run"], *sliced["checks"], *sliced["warnings"]):
            row["run_id"] = "run-3"
        sliced["run"].update(
            where="region is 'east' and day is 2025-05-08",
            slice={"region": "east", "day": "2025-05-08"},
            slice_types={"region": "string", "day": "date"},
        )
        other = document()
        for row in (other["run"], *other["checks"], *other["warnings"]):
            row["run_id"] = "run-2"
        other["run"].update(where="day ≥ 2025-05-08", slice=None, slice_types=None)

        runs = to_tables([document(), sliced, other])["runs"]

        assert runs["slice"].to_pylist() == [
            "{}",
            '{"day":"2025-05-08","region":"east"}',
            None,
        ]
        assert runs["slice_types"].to_pylist() == [
            "{}",
            '{"day":"date","region":"string"}',
            None,
        ]

    @pytest.mark.parametrize("target", ["run", "check"])
    def test_errors_remain_queryable_structs(self, target: str) -> None:
        saved = document()
        error = {
            key: value
            for key, value in saved["warnings"][0].items()
            if key not in ("run_id", "position")
        }
        error.update(step="compute", type="not_found", details={"retry": False})
        saved["run"]["status"] = "error"
        if target == "run":
            saved["run"]["error"] = error
        saved["checks"][0].update(
            status="not_run" if target == "run" else "error",
            error=None if target == "run" else error,
            applies_to=None,
            passing=None,
            failing=None,
            skipped=None,
            invalid=None,
            invalid_columns=[],
        )
        table = to_tables([saved])["runs" if target == "run" else "check_results"]
        recorded_error = table["error"][0].as_py()
        assert recorded_error["step"] == "compute"
        assert recorded_error["type"] == "not_found"
        assert json.loads(recorded_error["details"]) == {"retry": False}

    def test_labels_are_json_text_with_sorted_keys(self) -> None:
        labelled = document()
        labelled["run"]["labels"] = {"pipeline": "daily_orders", "commit": "a1b2c3d"}
        unlabelled = document()
        for row in (unlabelled["run"], *unlabelled["checks"], *unlabelled["warnings"]):
            row["run_id"] = "run-2"
        unlabelled["run"]["labels"] = {}

        runs = to_tables([labelled, unlabelled])["runs"]

        assert runs["labels"].to_pylist() == [
            '{"commit":"a1b2c3d","pipeline":"daily_orders"}',
            "{}",
        ]

    def test_engine_jobs_are_rows_that_find_their_run(self) -> None:
        first, second = document(), document()
        for row in (second["run"], *second["checks"], *second["warnings"]):
            row["run_id"] = "run-2"
        first["engine_jobs"] = [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-1"},
            {"run_id": "run-1", "position": 1, "step": "compute", "job_id": "q-2"},
        ]
        second["engine_jobs"] = [
            {"run_id": "run-2", "position": 0, "step": "clean_up", "job_id": "q-3"},
        ]

        jobs = to_tables([first, second])["engine_jobs"]

        assert jobs.to_pylist() == [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-1"},
            {"run_id": "run-1", "position": 1, "step": "compute", "job_id": "q-2"},
            {"run_id": "run-2", "position": 0, "step": "clean_up", "job_id": "q-3"},
        ]
        assert not jobs.schema.field("job_id").nullable

    def test_identical_deliveries_are_counted_once(self) -> None:
        saved = document()
        saved["engine_jobs"] = [
            {"run_id": "run-1", "position": 0, "step": "compute", "job_id": "q-1"}
        ]
        tables = to_tables([saved, deepcopy(saved)])
        assert {name: table.num_rows for name, table in tables.items()} == {
            "runs": 1,
            "deliveries": 0,
            "check_results": 1,
            "warnings": 1,
            "engine_jobs": 1,
            "check_definitions": 1,
        }

    def test_conflicting_deliveries_are_rejected_including_boolean_numeric_details(
        self,
    ) -> None:
        first, second = document(), document()
        first["warnings"][0]["details"]["flag"] = 1
        second["warnings"][0]["details"]["flag"] = True
        with pytest.raises(ValueError, match="Conflicting run records"):
            to_tables([first, second])

    def test_invalid_documents_are_rejected_before_arrow_conversion(self) -> None:
        saved = document()
        saved["checks"][0]["passing"] = "PRIVATE_VALUE"
        with pytest.raises(ValueError, match="checks/0/passing") as caught:
            to_tables([saved])
        assert "PRIVATE_VALUE" not in str(caught.value)

    def test_non_string_detail_keys_are_rejected_before_duplicate_comparison(
        self,
    ) -> None:
        saved = document()
        saved["warnings"][0]["details"][1] = "PRIVATE_VALUE"
        with pytest.raises(ValueError, match="strict JSON") as caught:
            to_tables([saved])
        assert "PRIVATE_VALUE" not in str(caught.value)


class TestToTablesDeliveries:
    def test_a_delivery_is_one_row_with_its_outcomes_by_column(self) -> None:
        saved = document()
        saved["delivery"] = delivered(rows=26).to_dict()

        (row,) = to_tables([saved])["deliveries"].to_pylist()

        assert row["run_id"] == saved["run"]["run_id"]
        assert row["adapter"] == "file_partition"
        assert json.loads(row["parameters"]) == {"file_date": "2026-11-12"}
        assert row["looked_at"] == datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC)
        assert (row["availability_status"], row["readable_status"]) == (
            "passed",
            "passed",
        )
        assert (row["schema_status"], row["schema_differences"]) == ("passed", [])
        assert (row["rows_status"], row["observed_rows"], row["min_rows"]) == (
            "passed",
            26,
            1,
        )
        assert json.loads(row["found"])[0]["size"] == 1204
        assert json.loads(row["observed_schema"]) == [
            {"name": "account_id", "type": "string"},
            {"name": "quantity", "type": "int64"},
        ]

    def test_parameters_are_one_value_to_group_by(self) -> None:
        saved = document()
        saved["delivery"] = delivered().to_dict()
        saved["delivery"]["availability"]["parameters"] = {"b": "2", "a": "1"}
        saved["delivery"]["availability"]["parameter_types"] = {
            "b": "integer",
            "a": "integer",
        }

        (row,) = to_tables([saved])["deliveries"].to_pylist()

        assert row["parameters"] == '{"a":"1","b":"2"}'


class TestDeliveryRecordShape:
    """Records of every delivery outcome load into one shape."""

    def test_every_outcome_has_the_same_keys_and_tables(self, tmp_path: Path) -> None:
        records = [qa.run(suite).to_dict() for suite in _every_outcome(tmp_path)]
        for record in records:
            validate(record)
        deliveries = [r["delivery"] for r in records if r["delivery"] is not None]
        # Each object, where present, has the same keys in every outcome.
        shapes: dict[str, set[frozenset[str]]] = {}
        for delivery in deliveries:
            for path, keys in _objects(delivery).items():
                shapes.setdefault(path, set()).add(keys)

        assert {d["status"] for d in deliveries} == {"passed", "failed", "not_run"}
        assert set(shapes) >= {"", ".availability", ".readable", ".rows"}
        assert [path for path, keys in shapes.items() if len(keys) > 1] == []
        whole = {name: t.schema for name, t in to_tables(records).items()}
        for part in ([records[0]], [records[1]], [records[-1]]):
            assert {name: t.schema for name, t in to_tables(part).items()} == whole


def _objects(value: object, path: str = "") -> dict[str, frozenset[str]]:
    """The keys of each object in a delivery, by its path; values are data."""
    if not isinstance(value, dict):
        return {}
    found = {path: frozenset(value)}
    for key, inner in value.items():
        if key not in ("parameters", "parameter_types", "details"):
            found |= _objects(inner, f"{path}.{key}")
    return found


def _every_outcome(root: Path) -> list[qa.Suite]:
    """Suites whose runs end in every delivery outcome, and one without."""

    class Denied:
        name = "denied.csv"
        delivery_kind = "file"

        def look(self) -> Looked:
            return Looked("denied.csv", (Found("denied.csv", 1),))

        def snapshot(self) -> Snapshot:
            raise SourceError("denied", error_type=ErrorType.PERMISSION_DENIED)

    empty = pa.table({"a": pa.array([], pa.string()), "n": pa.array([], pa.int64())})
    for landed, table in {
        "2026-11-12": pa.table({"a": ["x"], "n": [1]}),
        "2026-11-14": pa.table({"a": ["x"], "n": ["1"]}),
        "2026-11-15": empty,
    }.items():
        (root / f"file_date={landed}").mkdir()
        pq.write_table(table, root / f"file_date={landed}" / "part-0.parquet")
    (root / "file_date=2026-11-16").mkdir()
    (root / "file_date=2026-11-16" / "part-0.parquet").write_bytes(b"PAR1 no")
    folder = Folder(root, format="parquet", layout=Hive(file_date=pa.date32()))
    agreed = qa.Schema([("a", pa.string()), ("n", pa.int64())])
    trades = InMemory({"file_date": [date(2026, 11, 12)], "n": [1]}, name="trades")

    def on(
        dataset: object, availability: Availability, schema: qa.Schema | None = None
    ) -> qa.Suite:
        return qa.Suite(
            "s",
            dataset=dataset,  # type: ignore[arg-type]
            delivery=qa.Delivery(availability=availability, expected_schema=schema),
            checks=[],
        )

    def day(d: int) -> FilePartition:
        return FilePartition(file_date=date(2026, 11, d))

    return [
        on(folder, day(12), agreed),  # passed
        on(folder, day(13), agreed),  # not there
        on(folder, day(14), agreed),  # not as agreed
        on(folder, day(15), agreed),  # too few rows
        on(folder, day(16), agreed),  # unreadable
        on(folder, day(12)),  # no agreed schema
        on(trades, TablePartition(file_date=date(2026, 11, 13))),  # no rows
        on(Denied(), File()),  # found, then could not read: ERROR
        qa.Suite("plain", dataset=trades, checks=[]),  # no delivery
    ]
