import hashlib
import json
import math
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from support.definitions import (
    BETWEEN_VERSION,
    SUITE_VERSION,
    between_definition,
)
from support.deliveries import delivered, looked_source, not_there, read_source
from support.records import document

from quollara.core.missing import NAN, Missing
from quollara.core.record import read, schema
from quollara.core.result import (
    DeliveryResult,
    EngineJob,
    RunResult,
    SourceInfo,
    Status,
    Step,
)


class TestSchema:
    def test_is_valid_and_pins_the_published_contract_to_its_version(self) -> None:
        published = schema()
        Draft202012Validator.check_schema(published)
        digest = hashlib.sha256(
            json.dumps(published, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # Any change to the schema re-pins this digest, deliberately, in the
        # same change. After the first release, it also raises the version.
        assert published["properties"]["schema_version"]["const"] == 1
        assert digest == (
            "c354ca458a9e5633ea7a5ef942d713ac44e0be4813f3647811ffb1163b5dfe17"
        )

    def test_callers_cannot_change_the_packaged_contract(self) -> None:
        mutable = schema()
        mutable["properties"]["run"]["properties"].clear()
        assert "rows_read" in schema()["properties"]["run"]["properties"]


class TestRead:
    def test_replays_known_definitions_and_full_versions(self) -> None:
        restored = read(document())
        assert restored.checks[0].check_version == BETWEEN_VERSION
        assert restored.suite_version == SUITE_VERSION
        assert restored.check_definitions[0].to_dict() == between_definition()
        assert restored.to_dict() == document()

    @pytest.mark.parametrize(
        "change",
        [
            "missing",
            "duplicate",
            "unreferenced",
            "hash",
            "suite",
            "id",
            "rule_type",
            "null_check_version",
            "null_suite_version",
            "unknown_field",
        ],
    )
    def test_rejects_inconsistent_definition_joins_and_versions(
        self, change: str
    ) -> None:
        saved = document()
        match change:
            case "missing":
                saved["check_definitions"] = []
            case "duplicate":
                saved["check_definitions"] *= 2
            case "unreferenced":
                saved["checks"] = []
            case "hash":
                saved["check_definitions"][0]["definition"]["fields"]["high"] = 200
            case "suite":
                saved["run"]["suite_version"] = "0" * 64
            case "id":
                saved["checks"][0]["check_id"] = "renamed"
            case "rule_type":
                saved["checks"][0]["rule_type"] = "other"
            case "unknown_field":
                saved["checks"][0]["unknown"] = "unknown"
            case "null_check_version":
                saved["checks"][0]["check_version"] = None
            case "null_suite_version":
                saved["run"]["suite_version"] = None
        with pytest.raises(ValueError, match="Invalid run record"):
            read(saved)

    def test_definition_errors_never_quote_user_field_keys_or_values(self) -> None:
        saved = document()
        saved["check_definitions"][0]["definition"]["fields"]["PRIVATE_KEY"] = {
            "type": "PRIVATE_VALUE"
        }
        with pytest.raises(ValueError, match="check_definitions") as caught:
            read(saved)
        assert "PRIVATE" not in str(caught.value)

    def test_restores_a_slice_with_its_types(self) -> None:
        saved = document()
        saved["run"].update(
            where="day is 2025-05-08 and batch is 3",
            slice={"batch": "3", "day": "2025-05-08"},
            slice_types={"batch": "integer", "day": "date"},
        )

        restored = read(saved)

        assert restored.slice == {"batch": 3, "day": date(2025, 5, 8)}
        assert restored.to_dict() == saved

    def test_restores_a_selection_that_is_not_values(self) -> None:
        saved = document()
        saved["run"].update(where="day ≥ 2025-05-08", slice=None, slice_types=None)

        assert read(saved).slice is None

    @pytest.mark.parametrize(
        ("where", "selected", "types"),
        [
            ("day is 3", {"day": "3"}, None),
            ("day is 3", None, {"day": "integer"}),
            ("day is 3", {"day": "3"}, {"batch": "integer"}),
            ("day is 3", {"day": "03"}, {"day": "integer"}),
            ("day is 3", {"day": "three"}, {"day": "integer"}),
            (None, {"day": "3"}, {"day": "integer"}),
            ("day is 3", {}, {}),
        ],
        ids=[
            "no types",
            "no values",
            "types of other columns",
            "not the exact text",
            "not of its type",
            "values for every row",
            "empty for some rows",
        ],
    )
    def test_rejects_a_slice_that_does_not_fit(
        self, where: str | None, selected: Any, types: Any
    ) -> None:
        saved = document()
        saved["run"].update(where=where, slice=selected, slice_types=types)

        with pytest.raises(ValueError, match="Invalid run record at run"):
            read(saved)

    def test_restores_labels_and_engine_jobs(self) -> None:
        saved = document()
        saved["run"]["labels"] = {"commit": "a1b2c3d", "pipeline": "daily_orders"}
        saved["engine_jobs"] = [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-1"},
            {"run_id": "run-1", "position": 1, "step": "clean_up", "job_id": "q-2"},
        ]

        restored = read(saved)

        assert restored.labels == {"commit": "a1b2c3d", "pipeline": "daily_orders"}
        assert restored.engine_jobs == (
            EngineJob(Step.READ, "q-1"),
            EngineJob(Step.CLEAN_UP, "q-2"),
        )
        assert restored.to_dict() == saved

    @pytest.mark.parametrize(
        ("job", "path"),
        [
            ({"run_id": "other", "position": 0}, "engine_jobs/0/run_id"),
            ({"position": 1}, "engine_jobs/0/position"),
            ({"position": 0.0}, "engine_jobs/0/position"),
            ({"step": "decide"}, "engine_jobs/0/step"),
            ({"job_id": ""}, "engine_jobs/0/job_id"),
        ],
        ids=["another run", "out of order", "not an integer", "decide", "no ID"],
    )
    def test_rejects_an_engine_job_that_does_not_fit(
        self, job: dict[str, Any], path: str
    ) -> None:
        saved = document()
        row = {"run_id": "run-1", "position": 0, "step": "compute", "job_id": "q-1"}
        saved["engine_jobs"] = [row | job]

        with pytest.raises(ValueError, match=path):
            read(saved)

    @pytest.mark.parametrize(
        "labels",
        [{"": "x"}, {"PRIVATE_NAME": 1}, {"PRIVATE_NAME": None}],
        ids=["empty name", "number", "null"],
    )
    def test_rejects_labels_that_are_not_text_without_quoting_them(
        self, labels: dict[str, Any]
    ) -> None:
        saved = document()
        saved["run"]["labels"] = labels

        with pytest.raises(ValueError, match="run/labels") as caught:
            read(saved)
        assert "PRIVATE" not in str(caught.value)

    def test_aggregate_measurements_keep_unknown_row_counts(self) -> None:
        saved = document()
        saved["run"]["status"] = "passed"
        saved["checks"][0].update(
            status="passed",
            passing=None,
            failing=None,
            skipped=None,
            invalid=0,
            missing_columns=[],
            invalid_columns=[],
            observed="5",
            observed_type="integer",
            unit="count",
            required_minimum="5",
            required_minimum_type="integer",
        )
        restored = read(saved).checks[0]
        assert restored.applies_to == 5
        assert restored.observed == 5
        assert (restored.passing, restored.failing, restored.skipped) == (
            None,
            None,
            None,
        )
        assert restored.invalid == 0

    def test_restores_counts_metadata_and_typed_measurements(self) -> None:
        restored = read(document())

        assert restored.status is Status.FAILED
        assert restored.row_count == 5
        assert restored.duration == timedelta(seconds=1)
        checked = restored.check("between:quantity")
        assert (checked.passing, checked.failing, checked.skipped, checked.invalid) == (
            1,
            1,
            1,
            2,
        )
        assert checked.observed == 0.25
        assert checked.required is not None
        assert checked.required.minimum == 1.0
        assert checked.required.maximum is None
        assert restored.source is not None
        assert restored.source.fingerprint == "ab" * 32
        assert restored.source.details == {"format": "csv", "encoding": "utf-8"}
        assert restored.warnings[0].details["invalid"] == 2

    def test_accepts_a_live_result(self) -> None:
        result = RunResult(
            run_id="empty",
            suite="empty",
            dataset="empty",
            runtime="polars",
            quollara_version="0.1.0",
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            finished_at=datetime(2026, 1, 1, tzinfo=UTC),
            row_count=0,
            checks=(),
        )
        assert read(result).status is Status.PASSED
        assert read(result).row_count == 0

    @pytest.mark.parametrize(
        ("kind", "text", "expected"),
        [
            ("boolean", "true", True),
            ("boolean", "false", False),
            ("integer", "1208925819614629174706176", 2**80),
            ("float", "-0.0", -0.0),
            ("float", "0.125", 0.125),
            ("float", "Infinity", math.inf),
            ("float", "-Infinity", -math.inf),
            ("float", "NaN", math.nan),
            (
                "decimal",
                "12345678901234567890.123456789",
                Decimal("12345678901234567890.123456789"),
            ),
            ("decimal", "1.2300", Decimal("1.2300")),
            ("string", "déclaré", "déclaré"),
            ("date", "2025-01-02", date(2025, 1, 2)),
            (
                "datetime",
                "2025-01-02T03:04:05.123456+00:00",
                datetime(2025, 1, 2, 3, 4, 5, 123456, tzinfo=UTC),
            ),
            ("time", "03:04:05.123456", time(3, 4, 5, 123456)),
            ("duration", "-PT1.000001S", timedelta(microseconds=-1000001)),
            (None, None, None),
        ],
    )
    def test_decodes_scalar_types_without_losing_precision(
        self, kind: str | None, text: str | None, expected: Any
    ) -> None:
        saved = document()
        saved["checks"][0].update(observed=text, observed_type=kind)
        observed = read(saved).checks[0].observed

        assert type(observed) is type(expected)
        if isinstance(expected, float) and math.isnan(expected):
            assert isinstance(observed, float)
            assert math.isnan(observed)
        else:
            assert observed == expected
        if isinstance(observed, Decimal):
            assert str(observed) == text

    def test_decodes_both_required_bounds(self) -> None:
        saved = document()
        saved["checks"][0].update(
            required_minimum="0.123456789012345678901",
            required_minimum_type="decimal",
            required_maximum="0.123456789012345678902",
            required_maximum_type="decimal",
        )
        required = read(saved).checks[0].required
        assert required is not None
        assert required.minimum == Decimal("0.123456789012345678901")
        assert required.maximum == Decimal("0.123456789012345678902")

    @pytest.mark.parametrize("step", [s for s in Step if s is not Step.DECIDE])
    def test_preserves_a_run_error_and_the_checks_it_kept(self, step: Step) -> None:
        saved = document()
        saved["run"].update(
            status="error",
            error={
                "step": step.value,
                "type": "unavailable",
                "raised_by": "Runtime",
                "message": "The operation could not finish.",
                "cause": "ConnectionError",
                "engine_code": None,
                "details": {},
            },
        )
        if not step.checks_ran:
            saved["checks"][0].update(
                status="not_run",
                applies_to=None,
                passing=None,
                failing=None,
                skipped=None,
                invalid=None,
                invalid_columns=[],
                stopped_by="run",
            )
        restored = read(saved)
        assert restored.status is Status.ERROR
        assert restored.error is not None
        assert restored.error.step is step
        assert restored.checks[0].status is (
            Status.FAILED if step.checks_ran else Status.NOT_RUN
        )

    @pytest.mark.parametrize(
        ("section", "key", "value"),
        [
            ("run", "unknown_field", "extra"),
            ("run", "rows_read", True),
            ("run", "rows_read", 5.0),
            ("run", "rows_read", -1),
            ("run", "rows_read", 2**63),
            ("run", "started_at", "2026-10-30T13:00:00"),
            ("run", "started_at", "2026-10-30T13:00:00.1234567Z"),
            ("run", "finished_at", "2020-01-01T00:00:00Z"),
            ("run", "status", "passed"),
            ("run", "fingerprint_covers", None),
            ("run", "taken_at", None),
            ("run", "source_kind", None),
            ("check", "passing", 2),
            ("check", "passing", 1.0),
            ("check", "skipped", None),
            ("check", "applies_to", 6),
            ("check", "invalid", None),
            ("check", "run_id", "other"),
            ("check", "position", 1),
            ("check", "statement", ""),
            ("check", "observed_type", None),
            ("check", "status", "error"),
            ("check", "status", "not_run"),
            ("warning", "run_id", "other"),
            ("warning", "position", 1),
            ("warning", "position", 0.0),
            ("warning", "step", "decide"),
        ],
    )
    def test_rejects_inconsistent_or_malformed_fields(
        self, section: str, key: str, value: Any
    ) -> None:
        saved = document()
        target = saved["run"] if section == "run" else saved[f"{section}s"][0]
        target[key] = value
        with pytest.raises(ValueError, match="Invalid run record"):
            read(saved)

    @pytest.mark.parametrize(
        "kind",
        [
            "boolean",
            "integer",
            "float",
            "decimal",
            "date",
            "datetime",
            "time",
            "duration",
        ],
    )
    def test_decode_errors_never_quote_rejected_values(self, kind: str) -> None:
        saved = document()
        saved["checks"][0].update(observed="PRIVATE_VALUE", observed_type=kind)
        with pytest.raises(ValueError, match="checks/0/observed") as caught:
            read(saved)
        assert "PRIVATE_VALUE" not in str(caught.value)
        assert caught.value.__suppress_context__

    @pytest.mark.parametrize(
        ("kind", "text"),
        [
            ("float", "1e999"),
            ("integer", "01"),
            ("datetime", "2025-01-02T00:00:00.1234567"),
            ("duration", "PT999999999999999999999999999S"),
        ],
    )
    def test_rejects_encodings_that_would_change_when_decoded(
        self, kind: str, text: str
    ) -> None:
        saved = document()
        saved["checks"][0].update(observed=text, observed_type=kind)
        with pytest.raises(ValueError, match="scalar encoding"):
            read(saved)

    def test_rejects_duplicate_check_ids(self) -> None:
        saved = document()
        saved["checks"].append({**saved["checks"][0], "position": 1})
        with pytest.raises(ValueError, match="duplicate check IDs"):
            read(saved)

    @pytest.mark.parametrize(
        "value", [None, "{}", [], {"schema_version": 2}, {"schema_version": 1.0}]
    )
    def test_refuses_non_documents_and_unsupported_versions(self, value: Any) -> None:
        with pytest.raises(ValueError, match="Invalid run record"):
            read(value)

    def test_rejects_non_json_error_details(self) -> None:
        saved = document()
        saved["warnings"][0]["details"]["extra"] = math.nan
        with pytest.raises(ValueError, match="strict JSON"):
            read(saved)

    @pytest.mark.parametrize("key", [1, False, None])
    def test_rejects_detail_keys_that_json_would_coerce(self, key: Any) -> None:
        saved = document()
        saved["warnings"][0]["details"][key] = "PRIVATE_VALUE"
        with pytest.raises(ValueError, match="strict JSON") as caught:
            read(saved)
        assert "PRIVATE_VALUE" not in str(caught.value)

    def test_rejects_text_that_cannot_be_written_as_utf8(self) -> None:
        saved = document()
        saved["run"]["suite"] = "PRIVATE_VALUE\ud800"
        with pytest.raises(ValueError, match="strict JSON") as caught:
            read(saved)
        assert "PRIVATE_VALUE" not in str(caught.value)

    def test_error_paths_do_not_quote_connector_detail_keys(self) -> None:
        saved = document()
        saved["warnings"][0]["details"]["PRIVATE_KEY"] = ["PRIVATE_VALUE"]
        with pytest.raises(ValueError, match="warnings/0/details") as caught:
            read(saved)
        assert "PRIVATE" not in str(caught.value)


def with_delivery(
    delivery: DeliveryResult, source: SourceInfo, *, stopped_by: str | None = None
) -> dict[str, Any]:
    """The saved record, as a run of it with this delivery and source."""
    run = read(document())
    checks = run.checks
    if stopped_by is not None:
        checks = tuple(
            replace(
                c,
                status=Status.NOT_RUN,
                stopped_by=stopped_by,  # type: ignore[arg-type]
                observed=None,
                applies_to=None,
                passing=None,
                failing=None,
                skipped=None,
                invalid=None,
                missing_columns=(),
                invalid_columns=(),
                message=delivery.problem,
            )
            for c in checks
        )
    return replace(
        run, delivery=delivery, source=source, checks=checks, warnings=()
    ).to_dict()


class TestReadMissing:
    def test_restores_what_counted_as_missing(self) -> None:
        saved = document()
        saved["run"]["missing"] = {
            "kinds": [],
            "columns": {
                "price": [
                    {"kind": "not_a_number"},
                    {"value": "-999", "type": "integer"},
                ]
            },
        }

        restored = read(saved)

        assert restored.missing == Missing([], price=[NAN, -999])
        assert restored.to_dict() == saved

    @pytest.mark.parametrize(
        "missing",
        [
            {"kinds": ["blank"], "columns": {}},
            {"kinds": [], "columns": {"price": [{"value": "x", "type": "integer"}]}},
        ],
        ids=["unknown kind", "not its type"],
    )
    def test_refuses_what_is_not_a_kind_or_a_value(
        self, missing: dict[str, Any]
    ) -> None:
        saved = document()
        saved["run"]["missing"] = missing

        with pytest.raises(ValueError, match="Invalid run record at run"):
            read(saved)


class TestReadDelivery:
    def test_reads_back_the_delivery_and_its_source_as_recorded(self) -> None:
        saved = with_delivery(delivered(), read_source())

        restored = read(saved)

        assert restored.delivery == delivered()
        assert restored.source == read_source()
        assert restored.to_dict() == saved

    def test_reads_back_a_source_looked_at_and_a_delivery_not_there(self) -> None:
        saved = with_delivery(not_there(), looked_source(), stopped_by="availability")

        restored = read(saved)

        assert restored.delivery == not_there()
        assert restored.source == looked_source()
        assert restored.checks[0].stopped_by == "availability"
        assert restored.to_dict() == saved

    def test_a_check_that_ran_on_a_failed_delivery_is_refused(self) -> None:
        saved = with_delivery(delivered(), read_source())
        saved["delivery_steps"] = with_delivery(
            not_there(), looked_source(), stopped_by="availability"
        )["delivery_steps"]
        saved["run"].update(delivery_status="failed", status="failed")

        with pytest.raises(ValueError, match="Invalid run record at run"):
            read(saved)

    @pytest.mark.parametrize(
        ("path", "change"),
        [
            (
                "run/delivery_status",
                lambda d: d["run"].update(delivery_status="failed"),
            ),
            ("run/delivery_key", lambda d: d["run"].update(delivery_key="day=1")),
            (
                "run/delivery_parameter_types",
                lambda d: d["run"].update(delivery_parameter_types={}),
            ),
            (
                "run/delivery_parameters",
                lambda d: d["run"].update(delivery_parameters={"file_date": "12/11"}),
            ),
            ("delivery_steps", lambda d: d["run"].update(delivery_rows=0)),
            ("run/delivery_rows", lambda d: d["run"].update(delivery_rows=1.0)),
            (
                "run/delivery_version",
                lambda d: d["run"].update(delivery_version="b" * 64),
            ),
            (
                "delivery_definition/delivery_version",
                lambda d: d["delivery_definition"].update(min_rows=2),
            ),
            ("delivery_definition", lambda d: d.update(delivery_definition=None)),
            ("delivery_steps", lambda d: d["delivery_steps"].pop(2)),
            ("delivery_steps", lambda d: d["delivery_steps"].reverse()),
            (
                "delivery_steps/1/step",
                lambda d: d["delivery_steps"][1].update(step="availability"),
            ),
            (
                "delivery_steps/3",
                lambda d: d["delivery_steps"][3].update(stopped_by="run"),
            ),
            (
                "delivery_steps",
                lambda d: d["schema_mismatches"].append(
                    {
                        "run_id": "run-1",
                        "kind": "column_extra",
                        "column_name": "x",
                        "expected": None,
                        "observed": "int64",
                        "invalid": None,
                        "values": None,
                        "message": "extra column x",
                    }
                ),
            ),
            (
                "schema_mismatches/0",
                lambda d: d["schema_mismatches"].append(
                    {
                        "run_id": "run-1",
                        "kind": "columns_out_of_order",
                        "column_name": "x",
                        "expected": None,
                        "observed": None,
                        "invalid": None,
                        "values": None,
                        "message": "columns in the order x",
                    }
                ),
            ),
            ("source_files/0", lambda d: d["source_files"][0].update(size=1.0)),
            (
                "source_files/0/run_id",
                lambda d: d["source_files"][0].update(run_id="x"),
            ),
            ("run", lambda d: d["source_columns"][0].update(ordinal_position=2)),
            ("run", lambda d: d["source_files"].append(dict(d["source_files"][0]))),
        ],
    )
    def test_rejects_a_delivery_or_source_that_contradicts_itself(
        self, path: str, change: Any
    ) -> None:
        saved = with_delivery(delivered(), read_source())
        change(saved)

        with pytest.raises(ValueError, match=f"Invalid run record at {path}"):
            read(saved)

    @pytest.mark.parametrize(
        "change",
        [
            lambda d: d["run"].update(delivery_rows=3),
            lambda d: d.update(delivery_steps=[{"run_id": "run-1"}]),
            lambda d: d.update(source_files=[]) or d["run"].update(source_name=None),
        ],
        ids=["delivery facts", "steps", "source lists"],
    )
    def test_facts_need_the_part_they_are_about(self, change: Any) -> None:
        saved = document()
        saved["run"]["delivery_version"] = None
        change(saved)

        with pytest.raises(ValueError, match="Invalid run record"):
            read(saved)
