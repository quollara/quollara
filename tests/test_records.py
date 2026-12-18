import hashlib
import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.definitions import BETWEEN_VERSION, between_definition, suite_version_of
from support.deliveries import (
    DATA_VERSION,
    DEFINITION,
    FILE,
    WRITTEN_AT,
    delivered,
    read_source,
)
from support.records import document

import quollara as qa
from quollara.core import ir
from quollara.core.dataset import Snapshot
from quollara.core.delivery import Availability, Looked
from quollara.core.errors import ErrorType, SourceError
from quollara.core.record import read
from quollara.core.result import SourceFile
from quollara.delivery import File, FilePartition, TablePartition
from quollara.layouts import Hive
from quollara.records import schema, to_tables, validate
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import Folder, InMemory

HEAD = ["run_id", "suite", "delivery_key", "started_at"]
FACTS = (
    "delivery_steps",
    "check_results",
    "source_files",
    "source_columns",
    "schema_mismatches",
    "warnings",
    "engine_jobs",
)
DIMENSIONS = (
    "check_definitions",
    "check_columns",
    "delivery_definitions",
    "expected_columns",
    "reasons",
    "mismatch_kinds",
)


def as_run(saved: dict[str, Any], run_id: str) -> dict[str, Any]:
    """The same record, as another run's: every line carries the new ID."""
    copied = deepcopy(saved)
    copied["run"]["run_id"] = run_id
    for name in (*FACTS[:1], "checks", *FACTS[2:]):
        for row in copied.get(name, ()):
            row["run_id"] = run_id
    return copied


def with_delivery(**changes: Any) -> dict[str, Any]:
    """The saved record of a run of a delivery, built from results."""
    run = replace(read(document()), delivery=delivered(), source=read_source())
    return replace(run, **changes).to_dict()


class TestSchema:
    def test_exposes_the_current_published_contract(self) -> None:
        assert schema()["properties"]["schema_version"]["const"] == 1
        assert schema()["required"] == [
            "schema_version",
            "run",
            "delivery_steps",
            "source_files",
            "source_columns",
            "schema_mismatches",
            "checks",
            "warnings",
            "engine_jobs",
            "check_definitions",
            "delivery_definition",
        ]


class TestValidate:
    def test_accepts_a_saved_document_without_changing_it(self) -> None:
        saved = document()
        original = deepcopy(saved)
        validate(saved)
        assert saved == original

    @pytest.mark.parametrize(
        ("remove", "path"),
        [
            (lambda saved: saved["run"].pop("status"), "run/status"),
            (
                lambda saved: saved["checks"][0].pop("check_version"),
                "checks/0/check_version",
            ),
            (lambda saved: saved.pop("run"), "run"),
        ],
        ids=["a run's field", "a check's field", "a whole section"],
    )
    def test_a_missing_field_is_named(
        self, remove: Callable[[dict[str, Any]], object], path: str
    ) -> None:
        # From the 0.1.0 acceptance test, which saw only "at run".
        saved = document()
        remove(saved)

        expected = f"Invalid run record at {path}: missing."
        with pytest.raises(ValueError, match=f"^{re.escape(expected)}$"):
            validate(saved)


class TestToTables:
    def test_returns_the_runs_its_facts_and_the_dimensions(self) -> None:
        tables = to_tables([document()])

        assert list(tables) == ["runs", *FACTS, *DIMENSIONS]

    def test_every_fact_carries_the_run_header_keys(self) -> None:
        tables = to_tables([with_delivery()])

        (run,) = tables["runs"].select(HEAD).to_pylist()
        assert run == {
            "run_id": "run-1",
            "suite": "orders",
            "delivery_key": "file_date=2026-11-12",
            "started_at": datetime(2026, 10, 30, 13, 0, 0, 123456, tzinfo=UTC),
        }
        for name in FACTS:
            assert tables[name].schema.names[:4] == HEAD
            assert all(row == run for row in tables[name].select(HEAD).to_pylist())
            assert not tables[name].schema.field("run_id").nullable
        assert tables["delivery_steps"].num_rows == 4

    def test_deduplicates_definitions_across_runs_with_full_version_join_keys(
        self,
    ) -> None:
        tables = to_tables([document(), as_run(document(), "run-2")])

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

    def test_a_check_version_names_its_columns_once_in_the_bridge(self) -> None:
        tables = to_tables([document(), as_run(document(), "run-2")])

        assert tables["check_columns"].to_pylist() == [
            {"check_version": BETWEEN_VERSION, "column_name": "quantity"}
        ]

    def test_a_check_version_names_the_columns_its_where_reads(self) -> None:
        check = qa.rules.Absent("fine", where=ir.col("phone").eq("None"))
        data = qa.sources.InMemory({"fine": [1.0], "phone": ["x"]}, name="t")
        result = qa.run(
            qa.Suite("s", dataset=data, checks=[check]), runtime=PolarsRuntime()
        )

        tables = to_tables([json.loads(qa.report.to_json(result))])

        assert tables["check_columns"].to_pylist() == [
            {"check_version": result.checks[0].check_version, "column_name": name}
            for name in ("fine", "phone")
        ]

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

    def test_keeps_the_counts_of_each_run(self) -> None:
        tables = to_tables(iter([document(), as_run(document(), "run-2")]))

        assert tables["runs"]["run_id"].to_pylist() == ["run-1", "run-2"]
        assert tables["check_results"].select(
            ["run_id", "passing", "failing", "skipped", "invalid"]
        ).to_pylist() == [
            {"run_id": "run-1", "passing": 1, "failing": 1, "skipped": 1, "invalid": 2},
            {"run_id": "run-2", "passing": 1, "failing": 1, "skipped": 1, "invalid": 2},
        ]
        assert tables["check_results"].schema.field("passing").type == pa.int64()

    def test_times_are_utc_microseconds_and_maps_are_sorted_json_text(self) -> None:
        saved = document()
        saved["warnings"][0]["details"].update(retry=False, elapsed=0.125, absent=None)
        tables = to_tables([saved])

        assert tables["runs"]["started_at"][0].as_py() == datetime(
            2026, 10, 30, 13, 0, 0, 123456, tzinfo=UTC
        )
        assert tables["runs"].schema.field("finished_at").type == pa.timestamp(
            "us", tz="UTC"
        )
        assert tables["runs"]["source_details"].to_pylist() == [
            '{"encoding":"utf-8","format":"csv"}'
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

    @pytest.mark.parametrize("empty", [False, True])
    def test_declared_tables_survive_parquet_including_when_empty(
        self, tmp_path: Path, empty: bool
    ) -> None:
        tables = to_tables([] if empty else [with_delivery()])
        for name, table in tables.items():
            path = tmp_path / f"{name}.parquet"
            pq.write_table(table, path)
            restored = pq.read_table(path)
            assert restored.equals(table)
            assert restored.schema.metadata == {b"quollara.schema_version": b"1"}
        assert tables["reasons"].num_rows > 0

    def test_a_slice_is_json_text_with_sorted_keys(self) -> None:
        sliced = as_run(document(), "run-3")
        sliced["run"].update(
            where="region is 'east' and day is 2025-05-08",
            slice={"region": "east", "day": "2025-05-08"},
            slice_types={"region": "string", "day": "date"},
        )
        other = as_run(document(), "run-2")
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
    def test_an_error_is_flattened_into_columns(self, target: str) -> None:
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
            stopped_by="run" if target == "run" else None,
            applies_to=None,
            passing=None,
            failing=None,
            skipped=None,
            invalid=None,
            invalid_columns=[],
        )

        tables = to_tables([saved])

        (row,) = tables["runs" if target == "run" else "check_results"].to_pylist()
        assert (row["error_step"], row["error_type"]) == ("compute", "not_found")
        assert row["error_raised_by"] == "File"
        assert json.loads(row["error_details"]) == {"retry": False}
        assert "error" not in tables["runs"].schema.names
        (other,) = tables["check_results" if target == "run" else "runs"].to_pylist()
        assert other["error_type"] is None

    def test_what_counted_as_missing_is_json_text_with_sorted_keys(self) -> None:
        saved = document()
        saved["run"]["missing"] = {
            "kinds": [],
            "columns": {"price": [{"value": "-999", "type": "integer"}]},
        }

        (missing,) = to_tables([saved])["runs"]["missing"].to_pylist()

        assert isinstance(missing, str)
        assert json.loads(missing) == saved["run"]["missing"]
        assert missing == (
            '{"columns":{"price":[{"type":"integer","value":"-999"}]},"kinds":[]}'
        )

    def test_labels_are_json_text_with_sorted_keys(self) -> None:
        labelled = document()
        labelled["run"]["labels"] = {"pipeline": "daily_orders", "commit": "a1b2c3d"}
        unlabelled = as_run(document(), "run-2")
        unlabelled["run"]["labels"] = {}

        runs = to_tables([labelled, unlabelled])["runs"]

        assert runs["labels"].to_pylist() == [
            '{"commit":"a1b2c3d","pipeline":"daily_orders"}',
            "{}",
        ]

    def test_engine_jobs_are_rows_that_find_their_run(self) -> None:
        first, second = document(), as_run(document(), "run-2")
        first["engine_jobs"] = [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-1"},
            {"run_id": "run-1", "position": 1, "step": "compute", "job_id": "q-2"},
        ]
        second["engine_jobs"] = [
            {"run_id": "run-2", "position": 0, "step": "clean_up", "job_id": "q-3"},
        ]

        jobs = to_tables([first, second])["engine_jobs"]

        assert jobs.select(["run_id", "position", "step", "job_id"]).to_pylist() == [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-1"},
            {"run_id": "run-1", "position": 1, "step": "compute", "job_id": "q-2"},
            {"run_id": "run-2", "position": 0, "step": "clean_up", "job_id": "q-3"},
        ]
        assert not jobs.schema.field("job_id").nullable

    def test_identical_runs_are_counted_once(self) -> None:
        saved = with_delivery()
        tables = to_tables([saved, deepcopy(saved)])

        assert {name: tables[name].num_rows for name in ("runs", *FACTS)} == {
            "runs": 1,
            "delivery_steps": 4,
            "check_results": 1,
            "source_files": 1,
            "source_columns": 2,
            "schema_mismatches": 0,
            "warnings": 1,
            "engine_jobs": 0,
        }

    def test_conflicting_runs_are_rejected_including_boolean_numeric_details(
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

    def test_a_run_holds_its_delivery_and_source_facts(self) -> None:
        (run,) = to_tables([with_delivery()])["runs"].to_pylist()

        assert {k: v for k, v in run.items() if k.startswith("delivery_")} == {
            "delivery_key": "file_date=2026-11-12",
            "delivery_version": DEFINITION.version,
            "delivery_status": "passed",
            "delivery_looked_at": datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC),
            "delivery_rows": 2000,
            "delivery_written_at": WRITTEN_AT,
            "delivery_data_version": DATA_VERSION,
            "delivery_parameters": '{"file_date":"2026-11-12"}',
            "delivery_parameter_types": '{"file_date":"date"}',
        }
        assert (run["source_name"], run["source_fingerprint"]) == (
            "/landing/trips/file_date=2026-11-12/",
            "c" * 64,
        )

    def test_a_delivery_is_its_steps_files_and_columns_as_rows(self) -> None:
        tables = to_tables([with_delivery()])

        steps = tables["delivery_steps"].select(
            ["step", "status", "reason", "stopped_by", "statement"]
        )
        assert steps.to_pylist()[-1] == {
            "step": "rows",
            "status": "passed",
            "reason": None,
            "stopped_by": None,
            "statement": "trips has at least 1 row",
        }
        (found,) = tables["source_files"].drop_columns(HEAD).to_pylist()
        assert found == {
            "location": FILE.location,
            "size": 1204,
            "modified_at": datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC),
            "sha256": "b" * 64,
        }
        assert tables["source_columns"].drop_columns(HEAD).to_pylist() == [
            {
                "column_name": "pickup_zone",
                "ordinal_position": 1,
                "data_type": "string",
            },
            {"column_name": "quantity", "ordinal_position": 2, "data_type": "int64"},
        ]

    def test_a_delivery_version_is_one_definition_however_many_runs(self) -> None:
        monday = with_delivery()
        tuesday = as_run(monday, "run-2")

        tables = to_tables([monday, tuesday])

        assert tables["delivery_definitions"].to_pylist() == [
            {
                "delivery_version": DEFINITION.version,
                "adapter": "file_partition",
                "adapter_version": "1",
                "min_rows": 1,
                "order": "exact",
                "extra": "fail",
            }
        ]
        assert tables["expected_columns"].to_pylist() == [
            {
                "delivery_version": DEFINITION.version,
                "column_name": name,
                "ordinal_position": position,
                "data_type": kind,
            }
            for name, position, kind in [
                ("pickup_zone", 1, "string"),
                ("quantity", 2, "int64"),
            ]
        ]

    def test_reasons_are_the_shipped_catalogue_by_step(self) -> None:
        reasons = to_tables([])["reasons"].to_pylist()

        by_code = {row["code"]: row for row in reasons}
        assert len(by_code) == len(reasons)
        assert by_code["file_missing"] == {
            "step": "availability",
            "code": "file_missing",
            "meaning": "no file at the place",
            "details": [],
        }
        assert by_code["rows_too_few"]["details"] == ["rows", "min_rows"]
        # A mismatch's kind is not why a step failed: it has its own table.
        assert "column_missing" not in by_code

    def test_mismatch_kinds_are_the_shipped_catalogue(self) -> None:
        kinds = to_tables([])["mismatch_kinds"].to_pylist()

        assert [row["kind"] for row in kinds] == [
            "column_missing",
            "column_extra",
            "column_type_mismatch",
            "column_values_invalid",
            "columns_out_of_order",
        ]
        assert kinds[0]["meaning"] == "an expected column is not in the source"

    def test_records_of_every_outcome_load_into_one_model(self, tmp_path: Path) -> None:
        records = [
            qa.run(suite, runtime=PolarsRuntime()).to_dict()
            for suite in _every_outcome(tmp_path)
        ]

        tables = to_tables(records)

        statuses = tables["runs"].select(["run_id", "delivery_status"]).to_pylist()
        assert {row["delivery_status"] for row in statuses} == {
            "passed",
            "failed",
            "not_run",
            None,
        }
        # No field of a record is lost on the way into its table.
        for record in records:
            assert set(record["run"]) - {"error"} <= set(tables["runs"].schema.names)
            for name, table in [("checks", "check_results"), *[(f, f) for f in FACTS]]:
                for row in record.get(name, ()):
                    names = set(tables[table].schema.names)
                    assert set(row) - {"error"} <= names, name

    def test_real_runs_record_each_file_with_its_digest(self, tmp_path: Path) -> None:
        suites = _every_outcome(tmp_path)
        passed, unreadable = (
            qa.run(suites[0], runtime=PolarsRuntime()),
            qa.run(suites[4], runtime=PolarsRuntime()),
        )

        tables = to_tables([passed.to_dict(), unreadable.to_dict()])

        part = tmp_path / "file_date=2026-11-12" / "part-0.parquet"
        bad = tmp_path / "file_date=2026-11-16" / "part-0.parquet"
        files = tables["source_files"].select(["delivery_key", "location", "sha256"])
        assert files.to_pylist() == [
            {
                "delivery_key": "file_date=2026-11-12",
                "location": str(part),
                "sha256": hashlib.sha256(part.read_bytes()).hexdigest(),
            },
            {
                "delivery_key": "file_date=2026-11-16",
                "location": str(bad),
                "sha256": None,
            },
        ]
        columns = tables["source_columns"].select(
            ["run_id", "column_name", "data_type"]
        )
        assert [
            row for row in columns.to_pylist() if row["run_id"] == passed.run_id
        ] == [
            {"run_id": passed.run_id, "column_name": "a", "data_type": "string"},
            {"run_id": passed.run_id, "column_name": "n", "data_type": "int64"},
            {
                "run_id": passed.run_id,
                "column_name": "file_date",
                "data_type": "date32[day]",
            },
        ]
        steps = tables["delivery_steps"].select(
            ["run_id", "step", "reason", "stopped_by"]
        )
        assert [row for row in steps.to_pylist() if row["run_id"] == unreadable.run_id][
            1:
        ] == [
            {
                "run_id": unreadable.run_id,
                "step": "readable",
                "reason": "data_invalid",
                "stopped_by": None,
            },
            {
                "run_id": unreadable.run_id,
                "step": "expected_schema",
                "reason": None,
                "stopped_by": "readable",
            },
            {
                "run_id": unreadable.run_id,
                "step": "rows",
                "reason": None,
                "stopped_by": "readable",
            },
        ]

    def test_a_real_schema_mismatch_is_a_row_with_its_facts(
        self, tmp_path: Path
    ) -> None:
        mismatched = qa.run(_every_outcome(tmp_path)[2], runtime=PolarsRuntime())

        tables = to_tables([mismatched.to_dict()])

        assert tables["schema_mismatches"].drop_columns(HEAD).to_pylist() == [
            {
                "kind": "column_type_mismatch",
                "column_name": "n",
                "expected": "int64",
                "observed": "string",
                "invalid": None,
                "values": None,
                "message": "n is string, not int64",
            }
        ]


def _every_outcome(root: Path) -> list[qa.Suite]:
    """Suites whose runs end in every delivery outcome, and one without."""

    class Denied:
        name = "denied.csv"
        delivery_kind = "file"

        def look(self) -> Looked:
            return Looked("denied.csv", (SourceFile("denied.csv", 1),))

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
    expected = qa.Schema([("a", pa.string()), ("n", pa.int64())])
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
        on(folder, day(12), expected),  # passed
        on(folder, day(13), expected),  # not there
        on(folder, day(14), expected),  # not as expected
        on(folder, day(15), expected),  # too few rows
        on(folder, day(16), expected),  # unreadable
        on(folder, day(12)),  # no expected schema
        on(trades, TablePartition(file_date=date(2026, 11, 13))),  # no rows
        on(Denied(), File()),  # found, then could not read: ERROR
        qa.Suite("plain", dataset=trades, checks=[]),  # no delivery
    ]
