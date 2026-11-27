import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from support.definitions import (
    RESULT_BODY,
    between_definition,
    result_definition,
    suite_version_of,
    version_of,
)
from support.deliveries import (
    COLUMNS,
    DEFINITION,
    FILE,
    LOOKED_AT,
    STATED,
    delivered,
    looked_source,
    not_there,
    read_source,
    stopped,
)

from quollara.core.definition import CheckDefinition
from quollara.core.errors import ChecksFailedError, Detail, ErrorType
from quollara.core.result import (
    CheckResult,
    Column,
    Consistency,
    DeliveryDefinition,
    DeliveryResult,
    DeliveryStep,
    EngineJob,
    ErrorInfo,
    FingerprintCovers,
    FingerprintKind,
    Requirement,
    RunResult,
    SchemaMismatch,
    Severity,
    SourceFile,
    SourceInfo,
    SourceKind,
    Status,
    Step,
    Unit,
    checked_labels,
)

STARTED = datetime(2026, 10, 19, 14, 0, 0, tzinfo=UTC)


FINISHED = STARTED + timedelta(seconds=1.5)
NOT_NULL_VERSION = version_of("not_null", 1, json.loads(RESULT_BODY))
NOT_NULL_SUITE_VERSION = suite_version_of([("not_null:a", NOT_NULL_VERSION)])
RUN_STEPS = [step for step in Step if step is not Step.DECIDE]

MISSING = ErrorInfo(
    Step.COMPUTE,
    ErrorType.NOT_FOUND,
    "PolarsRuntime",
    "Could not compute the check: column 'a' not found.",
)


def check(
    status: Status, check_id: str = "not_null:a", stopped_by: str = "run"
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        rule_type="not_null",
        definition=result_definition("not_null"),
        description="a has no null values",
        columns=("a",),
        severity=Severity.WARN if status is Status.WARNED else Severity.ERROR,
        status=status,
        error=MISSING if status is Status.ERROR else None,
        applies_to=None if status in (Status.ERROR, Status.NOT_RUN) else 0,
        stopped_by=stopped_by if status is Status.NOT_RUN else None,  # type: ignore[arg-type]
    )


UNREADABLE = "Could not read dataset 'licences': no such file. No check ran."


def problem(step: Step, message: str = UNREADABLE) -> ErrorInfo:
    return ErrorInfo(
        step, ErrorType.NOT_FOUND, "File", message, cause="FileNotFoundError"
    )


def run_result(
    *checks: CheckResult,
    started_at: datetime = STARTED,
    finished_at: datetime = FINISHED,
    error: ErrorInfo | None = None,
    warnings: tuple[ErrorInfo, ...] = (),
    delivery: DeliveryResult | None = None,
    source: SourceInfo | None = None,
) -> RunResult:
    return RunResult(
        run_id="run-1",
        suite="business_licences",
        dataset="licences",
        runtime="polars",
        quollara_version="0.1.0",
        started_at=started_at,
        finished_at=finished_at,
        row_count=160039,
        checks=checks,
        error=error,
        warnings=warnings,
        delivery=delivery,
        source=source,
    )


@dataclass(frozen=True)
class RuleLike:
    check_id: str


SHA256 = "3f9a1c2b4d5e" + "0" * 52


class TestStatus:
    def test_statuses_are_declared_from_best_to_worst(self) -> None:
        assert list(Status) == [
            Status.PASSED,
            Status.WARNED,
            Status.NOT_RUN,
            Status.FAILED,
            Status.ERROR,
        ]

    @pytest.mark.parametrize(
        ("status", "passing"),
        [
            (Status.PASSED, True),
            (Status.WARNED, True),
            (Status.NOT_RUN, False),
            (Status.FAILED, False),
            (Status.ERROR, False),
        ],
    )
    def test_only_passed_and_warned_statuses_pass(
        self, status: Status, passing: bool
    ) -> None:
        assert status.is_passing is passing

    @pytest.mark.parametrize(
        ("statuses", "worst"),
        [
            ([], Status.PASSED),
            ([Status.PASSED, Status.WARNED], Status.WARNED),
            ([Status.ERROR, Status.WARNED, Status.PASSED], Status.ERROR),
            ([Status.FAILED, Status.WARNED], Status.FAILED),
            ([Status.WARNED, Status.NOT_RUN], Status.NOT_RUN),
            ([Status.NOT_RUN, Status.FAILED], Status.FAILED),
        ],
    )
    def test_worst_uses_declaration_order_not_string_order(
        self, statuses: list[Status], worst: Status
    ) -> None:
        assert Status.worst(statuses) is worst


class TestRequirement:
    @pytest.mark.parametrize(
        ("requirement", "admitted", "refused"),
        [
            (Requirement(minimum=0.98), [0.98, 0.99, 1.0], [0.9799, math.nan, None]),
            (Requirement(maximum=5), [0, 5], [6, None]),
            (Requirement(1, 25), [1, 13, 25], [0, 26]),
            (Requirement(3, 3), [3], [2, 4]),
            (
                Requirement(minimum=date(2026, 10, 13)),
                [date(2026, 10, 13), date(2026, 10, 20)],
                [date(2026, 10, 12)],
            ),
        ],
        ids=["minimum", "maximum", "both ends", "equal ends", "dates"],
    )
    def test_a_requirement_admits_the_values_in_its_inclusive_range(
        self, requirement: Requirement, admitted: list[Any], refused: list[Any]
    ) -> None:
        assert [requirement.admits(value) for value in admitted] == [True] * len(
            admitted
        )
        assert [requirement.admits(value) for value in refused] == [False] * len(
            refused
        )

    @pytest.mark.parametrize(
        ("minimum", "maximum", "message"),
        [
            (None, None, "needs a minimum, a maximum, or both"),
            (math.nan, None, "must not be NaN"),
            (None, Decimal("NaN"), "must not be NaN"),
            (26, 1, "minimum 26 is greater than its maximum 1"),
        ],
        ids=["no ends", "NaN minimum", "NaN maximum", "reversed"],
    )
    def test_invalid_requirements_are_rejected(
        self, minimum: Any, maximum: Any, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            Requirement(minimum, maximum)

    def test_ends_and_values_that_cannot_be_compared_raise_type_error(self) -> None:
        with pytest.raises(TypeError):
            Requirement(date(2026, 10, 13), 25)
        with pytest.raises(TypeError):
            Requirement(minimum=1).admits("text")


class TestCheckResult:
    def test_definition_cannot_be_omitted(self) -> None:
        fields: dict[str, Any] = {
            "check_id": "manual",
            "rule_type": "manual",
            "description": "manual result",
            "columns": (),
            "severity": Severity.ERROR,
            "status": Status.NOT_RUN,
        }
        with pytest.raises(TypeError, match="definition"):
            CheckResult(**fields)

    @pytest.mark.parametrize("definition", [None, {}, "PRIVATE_VALUE"])
    def test_every_result_requires_definition_metadata(self, definition: Any) -> None:
        with pytest.raises(ValueError, match="needs a recorded definition") as caught:
            replace(check(Status.PASSED), definition=definition)
        assert "PRIVATE" not in str(caught.value)

    def test_definition_must_match_the_rule_type(self) -> None:
        definition = CheckDefinition.from_dict(between_definition())
        with pytest.raises(ValueError, match="rule type"):
            replace(check(Status.PASSED), definition=definition)

    @pytest.mark.parametrize(
        ("statement", "kept"),
        [("", "a has no null values"), ("a matches '^x$'", "a matches '^x$'")],
        ids=["defaults to the description", "kept"],
    )
    def test_a_result_always_has_a_statement(self, statement: str, kept: str) -> None:
        result = CheckResult(
            check_id="not_null:a",
            rule_type="not_null",
            definition=result_definition("not_null"),
            description="a has no null values",
            columns=("a",),
            severity=Severity.ERROR,
            status=Status.PASSED,
            statement=statement,
            applies_to=0,
        )

        assert result.statement == kept
        assert result.to_dict()["statement"] == kept

    def test_the_five_counts_are_recorded_together(self) -> None:
        result = CheckResult(
            check_id="in_set:Ward",
            rule_type="in_set",
            definition=result_definition("in_set"),
            description="Ward is one of the 25 wards",
            columns=("Ward",),
            severity=Severity.ERROR,
            status=Status.FAILED,
            applies_to=20,
            passing=15,
            failing=0,
            skipped=3,
            invalid=2,
            missing_columns=("Ward",),
            invalid_columns=("Ward",),
        )

        recorded = result.to_dict()
        keys = ("applies_to", "passing", "failing", "skipped", "invalid")
        assert [recorded[key] for key in keys] == [20, 15, 0, 3, 2]
        assert recorded["invalid_columns"] == ["Ward"]

    def test_a_check_that_decided_has_no_invalid_rows_unless_given(self) -> None:
        assert check(Status.PASSED).invalid == 0
        assert check(Status.NOT_RUN).invalid is None

    @pytest.mark.parametrize(
        ("counts", "message"),
        [
            ((20, 16, 0, 3, 0), "must add up to applies_to"),
            ((20, 17, 0, 3, 1), "must add up to applies_to"),
            ((20, 17, None, 3, 0), "given together"),
            ((20, 21, -1, 0, 0), "must not be negative"),
            ((None, None, None, None, None), "applies_to is set if and only if"),
            ((2, None, None, None, 3), "invalid must be from 0 to applies_to"),
        ],
        ids=[
            "do not add up",
            "invalid on top",
            "one missing",
            "negative",
            "no applies_to",
            "too many invalid",
        ],
    )
    def test_counts_that_do_not_say_what_happened_are_refused(
        self, counts: tuple[int | None, ...], message: str
    ) -> None:
        applies_to, passing, failing, skipped, invalid = counts
        with pytest.raises(ValueError, match=message):
            CheckResult(
                check_id="in_set:Ward",
                rule_type="in_set",
                definition=result_definition("in_set"),
                description="d",
                columns=(),
                severity=Severity.ERROR,
                status=Status.PASSED,
                applies_to=applies_to,
                passing=passing,
                failing=failing,
                skipped=skipped,
                invalid=invalid,
            )

    def test_invalid_columns_need_invalid_rows(self) -> None:
        with pytest.raises(ValueError, match="columns of invalid rows"):
            replace(check(Status.PASSED), invalid_columns=("a",))

    @pytest.mark.parametrize("status", [Status.ERROR, Status.NOT_RUN])
    def test_a_check_that_did_not_decide_counts_nothing(self, status: Status) -> None:
        with pytest.raises(ValueError, match="applies_to is set if and only if"):
            CheckResult(
                check_id="c",
                rule_type="k",
                definition=result_definition("k"),
                description="d",
                columns=(),
                severity=Severity.ERROR,
                status=status,
                error=MISSING if status is Status.ERROR else None,
                applies_to=3,
                stopped_by="run" if status is Status.NOT_RUN else None,
            )

    def test_a_check_that_did_not_run_says_what_stopped_it(self) -> None:
        assert check(Status.NOT_RUN, stopped_by="readable").to_dict()["stopped_by"] == (
            "readable"
        )
        with pytest.raises(ValueError, match="stopped_by is set if and only if"):
            replace(check(Status.NOT_RUN), stopped_by=None)
        with pytest.raises(ValueError, match="stopped_by is set if and only if"):
            replace(check(Status.PASSED), stopped_by="run")
        with pytest.raises(ValueError, match="stopped_by is one of"):
            replace(check(Status.NOT_RUN), stopped_by="checks")  # type: ignore[arg-type]

    def test_a_check_of_an_aggregate_applies_to_rows_without_judging_them(
        self,
    ) -> None:
        result = CheckResult(
            check_id="at_most_rows",
            rule_type="at_most_rows",
            definition=result_definition("at_most_rows"),
            description="at most 500 rows",
            columns=(),
            severity=Severity.ERROR,
            status=Status.PASSED,
            applies_to=20,
        )

        assert (result.applies_to, result.passing, result.failing) == (20, None, None)

    @pytest.mark.parametrize(
        ("status", "error"), [(Status.ERROR, None), (Status.FAILED, MISSING)]
    )
    def test_error_is_set_exactly_when_status_is_error(
        self, status: Status, error: ErrorInfo | None
    ) -> None:
        with pytest.raises(ValueError, match="if and only if"):
            CheckResult(
                check_id="c",
                rule_type="k",
                definition=result_definition("k"),
                description="d",
                columns=(),
                severity=Severity.ERROR,
                status=status,
                error=error,
            )

    @pytest.mark.parametrize("step", [Step.COMPUTE, Step.DECIDE], ids=str)
    def test_an_error_is_recorded_as_a_run_error_is(self, step: Step) -> None:
        error = replace(MISSING, step=step, details={"query_id": "q1"})

        result = CheckResult(
            check_id="c",
            rule_type="k",
            definition=result_definition("k"),
            description="d",
            columns=(),
            severity=Severity.ERROR,
            status=Status.ERROR,
            error=error,
        )

        assert result.to_dict()["error"] == {
            "step": step.value,
            "type": "not_found",
            "raised_by": "PolarsRuntime",
            "cause": None,
            "engine_code": None,
            "message": "Could not compute the check: column 'a' not found.",
            "details": {"query_id": "q1"},
        }

    @pytest.mark.parametrize(
        "step", [Step.READ, Step.LOAD_FAILING_ROWS, Step.CLEAN_UP], ids=str
    )
    def test_an_error_stops_only_where_a_check_can(self, step: Step) -> None:
        with pytest.raises(ValueError, match="stops at compute or decide"):
            CheckResult(
                check_id="c",
                rule_type="k",
                definition=result_definition("k"),
                description="d",
                columns=(),
                severity=Severity.ERROR,
                status=Status.ERROR,
                error=replace(MISSING, step=step),
            )

    @pytest.mark.parametrize(
        ("value", "encoded", "type_name"),
        [
            (math.nan, "NaN", "float"),
            (math.inf, "Infinity", "float"),
            (-math.inf, "-Infinity", "float"),
            (1.5, "1.5", "float"),
            (7, "7", "integer"),
            (Decimal("1.50"), "1.50", "decimal"),
            (date(2026, 10, 19), "2026-10-19", "date"),
            (
                datetime(2026, 10, 19, 14, 30, tzinfo=UTC),
                "2026-10-19T14:30:00+00:00",
                "datetime",
            ),
            (time(14, 30), "14:30:00", "time"),
            (timedelta(hours=1, minutes=30), "PT5400S", "duration"),
            (timedelta(milliseconds=1500), "PT1.5S", "duration"),
            (-timedelta(seconds=2), "-PT2S", "duration"),
            (True, "true", "boolean"),
            ("text", "text", "string"),
            ("2026-10-19", "2026-10-19", "string"),
            (None, None, None),
        ],
        ids=repr,
    )
    def test_values_are_encoded_as_strict_json_with_their_type(
        self, value: Any, encoded: Any, type_name: str | None
    ) -> None:
        result = run_result(
            CheckResult(
                check_id="c",
                rule_type="custom",
                definition=result_definition("custom"),
                description="d",
                columns=(),
                severity=Severity.ERROR,
                status=Status.PASSED,
                applies_to=1,
                observed=value,
                # A range's ends are encoded as observed values are; NaN and
                # None cannot be an end.
                required=None
                if value is None or value != value
                else Requirement(value),
            )
        )

        data = json.loads(json.dumps(result.to_dict(), allow_nan=False))

        encoded_check = data["checks"][0]
        assert (encoded_check["observed"], encoded_check["observed_type"]) == (
            encoded,
            type_name,
        )
        if encoded_check["required_minimum"] is not None:
            assert (
                encoded_check["required_minimum"],
                encoded_check["required_minimum_type"],
            ) == (
                encoded,
                type_name,
            )

    def test_the_unit_and_range_are_recorded_with_the_type_of_each_end(self) -> None:
        result = run_result(
            CheckResult(
                check_id="updated_since:a",
                rule_type="updated_since",
                definition=result_definition("updated_since"),
                description="a has a value on or after 2026-10-13",
                columns=("a",),
                severity=Severity.ERROR,
                status=Status.PASSED,
                applies_to=100,
                observed=0.99,
                unit=Unit.SHARE,
                required=Requirement(Decimal("0.98"), 1.0),
            ),
            CheckResult(
                check_id="updated_since:b",
                rule_type="updated_since",
                definition=result_definition("updated_since"),
                description="b has a value on or after 2026-10-13",
                columns=("b",),
                severity=Severity.ERROR,
                status=Status.PASSED,
                applies_to=100,
                observed=date(2026, 10, 20),
                required=Requirement(minimum=date(2026, 10, 13)),
            ),
        )

        share, latest = json.loads(json.dumps(result.to_dict(), allow_nan=False))[
            "checks"
        ]

        assert (
            share["unit"],
            {key: value for key, value in share.items() if key.startswith("required_")},
        ) == (
            "share",
            {
                "required_minimum": "0.98",
                "required_minimum_type": "decimal",
                "required_maximum": "1.0",
                "required_maximum_type": "float",
            },
        )
        assert (
            latest["unit"],
            {
                key: value
                for key, value in latest.items()
                if key.startswith("required_")
            },
        ) == (
            None,
            {
                "required_minimum": "2026-10-13",
                "required_minimum_type": "date",
                "required_maximum": None,
                "required_maximum_type": None,
            },
        )

    def test_skipped_rows_and_their_missing_columns_are_in_the_json(self) -> None:
        result = run_result(
            CheckResult(
                check_id="unique:order_id,sku",
                rule_type="unique",
                definition=result_definition("unique"),
                description="the combination of order_id and sku is unique",
                columns=("order_id", "sku"),
                severity=Severity.ERROR,
                status=Status.PASSED,
                observed=1.0,
                unit=Unit.SHARE,
                applies_to=10,
                passing=7,
                failing=0,
                skipped=3,
                missing_columns=("order_id", "sku"),
            )
        )

        (entry,) = json.loads(json.dumps(result.to_dict()))["checks"]

        assert (entry["skipped"], entry["missing_columns"]) == (3, ["order_id", "sku"])


class TestSourceInfo:
    def test_is_recorded_as_json(self) -> None:
        snapshot = SourceInfo(
            name="https://example.org/licences.csv",
            kind=SourceKind.FILE,
            taken_at=STARTED,
            data_as_of=STARTED - timedelta(seconds=2),
            modified_at=STARTED.astimezone(timezone(timedelta(hours=-4))),
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=SHA256,
            fingerprint_covers=FingerprintCovers.FILE,
            consistency=Consistency.COPY,
        )
        result = RunResult(
            run_id="run-1",
            suite="licences",
            dataset="licences",
            runtime="polars",
            quollara_version="0.1.0",
            started_at=STARTED,
            finished_at=FINISHED,
            row_count=3,
            checks=(),
            source=snapshot,
        )

        data = json.loads(json.dumps(result.to_dict(), allow_nan=False))

        assert {key: data["run"][key] for key in snapshot.to_dict()} == {
            "source_name": "https://example.org/licences.csv",
            "source_kind": "file",
            "source_taken_at": "2026-10-19T14:00:00+00:00",
            "source_data_as_of": "2026-10-19T13:59:58+00:00",
            "source_modified_at": "2026-10-19T10:00:00-04:00",
            "source_fingerprint_kind": "sha256",
            "source_fingerprint": SHA256,
            "source_fingerprint_covers": "file",
            "source_consistency": "copy",
            "source_details": {},
            "engine_version": None,
        }

    def test_needs_only_a_source_and_when_it_was_taken(self) -> None:
        snapshot = SourceInfo(name="in-memory DataFrame", taken_at=STARTED)

        assert snapshot.to_dict() == {
            "source_name": "in-memory DataFrame",
            "source_kind": "unknown",
            "source_taken_at": "2026-10-19T14:00:00+00:00",
            "source_data_as_of": None,
            "source_modified_at": None,
            "source_fingerprint_kind": None,
            "source_fingerprint": None,
            "source_fingerprint_covers": None,
            "source_consistency": "unknown",
            "source_details": {},
            "engine_version": None,
        }
        assert snapshot.read

    def test_a_source_looked_at_but_not_read_has_its_name_kind_and_files(
        self,
    ) -> None:
        looked = SourceInfo(
            name="/landing/a/", kind=SourceKind.FILE, files=(SourceFile("/a/x"),)
        )

        assert not looked.read
        assert looked.to_dict()["source_taken_at"] is None

    @pytest.mark.parametrize(
        "change",
        [
            {"data_as_of": STARTED},
            {"modified_at": STARTED},
            {"engine_version": "1"},
            {"details": {"member": "a.csv"}},
            {"consistency": Consistency.COPY},
            {"columns": (Column("a", 1, "int64"),)},
            {"files": (SourceFile("/a/x", sha256="d" * 64),)},
            {
                "fingerprint_kind": FingerprintKind.SHA256,
                "fingerprint": "d" * 64,
                "fingerprint_covers": FingerprintCovers.FILE,
            },
        ],
    )
    def test_a_source_not_read_holds_nothing_a_read_would_give(
        self, change: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="not read has only its name"):
            SourceInfo(name="/landing/a/", **change)

    def test_lists_each_file_once(self) -> None:
        with pytest.raises(ValueError, match="each file once"):
            SourceInfo(name="/a/", files=(SourceFile("/a/x"), SourceFile("/a/x")))
        with pytest.raises(TypeError, match="SourceFile values"):
            SourceInfo(name="/a/", files=("/a/x",))  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("columns", "message"),
        [
            ((Column("a", 2, "int64"),), "numbered 1, 2"),
            ((Column("a", 1, "int64"), Column("a", 2, "int64")), "each column once"),
        ],
    )
    def test_columns_are_numbered_in_order_each_name_once(
        self, columns: tuple[Column, ...], message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            SourceInfo(name="t", taken_at=STARTED, columns=columns)

    def test_server_time_need_not_precede_the_client_clock(self) -> None:
        snapshot = SourceInfo(
            name="bigquery://p.d.t", taken_at=STARTED, data_as_of=FINISHED
        )

        assert (
            snapshot.to_dict()["source_data_as_of"]
            == "2026-10-19T14:00:01.500000+00:00"
        )

    @pytest.mark.parametrize("kind", ["etag", "iceberg_snapshot", "delta_version"])
    def test_opaque_tokens_and_engine_versions_keep_their_text(self, kind: str) -> None:
        snapshot = SourceInfo(
            name="table",
            taken_at=STARTED,
            fingerprint_kind=FingerprintKind(kind),
            fingerprint="AbC==",
            fingerprint_covers=FingerprintCovers.TABLE,
            engine_version="16.0.4305.5",
        )

        record = snapshot.to_dict()
        assert record["source_fingerprint"] == "AbC=="
        assert record["source_fingerprint_kind"] == kind
        assert record["engine_version"] == "16.0.4305.5"

    def test_known_strings_are_normalized_to_enums(self) -> None:
        fields: dict[str, Any] = {
            "kind": "table",
            "consistency": "time_travel",
            "fingerprint_kind": "etag",
            "fingerprint": "token",
            "fingerprint_covers": "table_metadata",
        }
        snapshot = SourceInfo(name="table", taken_at=STARTED, **fields)

        assert snapshot.kind is SourceKind.TABLE
        assert snapshot.consistency is Consistency.TIME_TRAVEL
        assert snapshot.fingerprint_kind is FingerprintKind.ETAG
        assert snapshot.fingerprint_covers is FingerprintCovers.TABLE_METADATA

    @pytest.mark.parametrize(
        "field",
        ["kind", "consistency", "fingerprint_kind", "fingerprint_covers"],
    )
    def test_unknown_enum_values_are_rejected(self, field: str) -> None:
        fields: dict[str, Any] = {field: "invented"}
        with pytest.raises(ValueError, match="not a valid"):
            SourceInfo(name="table", taken_at=STARTED, **fields)

    @pytest.mark.parametrize(
        "omitted",
        [
            ("fingerprint_kind",),
            ("fingerprint",),
            ("fingerprint_covers",),
            ("fingerprint_kind", "fingerprint"),
            ("fingerprint_kind", "fingerprint_covers"),
            ("fingerprint", "fingerprint_covers"),
        ],
    )
    def test_partial_fingerprints_are_rejected(self, omitted: tuple[str, ...]) -> None:
        fields: dict[str, Any] = {
            "fingerprint_kind": FingerprintKind.ETAG,
            "fingerprint": "token",
            "fingerprint_covers": FingerprintCovers.TABLE_METADATA,
        }
        for name in omitted:
            fields[name] = None

        with pytest.raises(ValueError, match="given together"):
            SourceInfo(name="table", taken_at=STARTED, **fields)

    @pytest.mark.parametrize("token", ["3f9a1c", SHA256.upper(), "g" * 64])
    def test_malformed_sha256_is_rejected(self, token: str) -> None:
        with pytest.raises(ValueError, match="sha256 must be 64 lowercase hexadecimal"):
            SourceInfo(
                name="file",
                taken_at=STARTED,
                fingerprint_kind=FingerprintKind.SHA256,
                fingerprint=token,
                fingerprint_covers=FingerprintCovers.FILE,
            )

    @pytest.mark.parametrize("field", ["fingerprint", "engine_version"])
    @pytest.mark.parametrize(
        ("value", "exception", "message"),
        [
            ("", ValueError, "must not be empty"),
            (12, TypeError, "must be a string"),
        ],
    )
    def test_tokens_require_nonempty_text(
        self, field: str, value: Any, exception: type[Exception], message: str
    ) -> None:
        fields: dict[str, Any] = {field: value}
        if field == "fingerprint":
            fields.update(
                fingerprint_kind=FingerprintKind.ETAG,
                fingerprint_covers=FingerprintCovers.TABLE_METADATA,
            )
        with pytest.raises(exception, match=message):
            SourceInfo(name="table", taken_at=STARTED, **fields)

    def test_details_are_immutable_and_json_serializable(self) -> None:
        details = {"member": "requests.csv", "encoding": "cp1252"}
        snapshot = SourceInfo(name="requests.zip", taken_at=STARTED, details=details)
        details["encoding"] = "utf-8"

        with pytest.raises(TypeError):
            snapshot.details["encoding"] = "utf-8"  # type: ignore[index]

        assert json.loads(json.dumps(snapshot.to_dict()))["source_details"] == {
            "member": "requests.csv",
            "encoding": "cp1252",
        }

    @pytest.mark.parametrize("details", [{1: "value"}, {"key": 1}])
    def test_details_reject_values_that_are_not_text(
        self, details: dict[Any, Any]
    ) -> None:
        with pytest.raises(TypeError, match="strings to strings"):
            SourceInfo(name="orders.csv", taken_at=STARTED, details=details)

    def test_details_require_nonempty_keys(self) -> None:
        with pytest.raises(ValueError, match="keys must not be empty"):
            SourceInfo(name="orders.csv", taken_at=STARTED, details={"": "value"})

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"name": ""}, "name must be a non-empty string"),
            (
                {"taken_at": STARTED.replace(tzinfo=None)},
                "taken_at must be timezone-aware",
            ),
            (
                {"modified_at": STARTED.replace(tzinfo=None)},
                "modified_at must be timezone-aware",
            ),
            (
                {"data_as_of": STARTED.replace(tzinfo=None)},
                "data_as_of must be timezone-aware",
            ),
        ],
        ids=[
            "empty name",
            "naive taken_at",
            "naive modified_at",
            "naive data_as_of",
        ],
    )
    def test_invalid_sources_are_rejected(
        self, changes: dict[str, Any], message: str
    ) -> None:
        fields: dict[str, Any] = {"name": "orders.csv", "taken_at": STARTED} | changes

        with pytest.raises(ValueError, match=message):
            SourceInfo(**fields)


class TestRunResult:
    @pytest.mark.parametrize(
        ("statuses", "passed", "overall"),
        [
            ((), True, Status.PASSED),
            ((Status.PASSED,), True, Status.PASSED),
            ((Status.PASSED, Status.WARNED), True, Status.WARNED),
            ((Status.WARNED, Status.FAILED), False, Status.FAILED),
            ((Status.FAILED, Status.ERROR), False, Status.ERROR),
            ((Status.ERROR, Status.PASSED), False, Status.ERROR),
        ],
    )
    def test_passed_and_overall_status_follow_worst_check(
        self, statuses: tuple[Status, ...], passed: bool, overall: Status
    ) -> None:
        result = run_result(*(check(s, f"check_{i}") for i, s in enumerate(statuses)))

        assert result.passed is passed
        assert result.status is overall

    @pytest.mark.parametrize("status", [Status.FAILED, Status.ERROR])
    def test_raise_for_failures_names_checks_that_did_not_pass(
        self, status: Status
    ) -> None:
        result = run_result(check(Status.PASSED, "ok"), check(status, "bad"))

        with pytest.raises(ChecksFailedError) as excinfo:
            result.raise_for_failures()

        assert excinfo.value.result is result
        assert str(excinfo.value) == (
            "suite 'business_licences' did not pass: 1 of 2 checks did not pass: "
            f"bad ({status.value})"
        )

    def test_raise_for_failures_ignores_passes_and_warnings(self) -> None:
        run_result(
            check(Status.PASSED, "ok"), check(Status.WARNED, "meh")
        ).raise_for_failures()

    def test_status_counts_include_every_status(self) -> None:
        result = run_result(
            check(Status.PASSED, "a"),
            check(Status.PASSED, "b"),
            check(Status.FAILED, "c"),
        )

        assert result.status_counts == {
            Status.PASSED: 2,
            Status.WARNED: 0,
            Status.NOT_RUN: 0,
            Status.FAILED: 1,
            Status.ERROR: 0,
        }

    def test_a_run_of_every_row_has_the_empty_slice(self) -> None:
        result = run_result()

        assert result.slice == {}
        run = result.to_dict()["run"]
        assert (run["slice"], run["slice_types"]) == ({}, {})

    def test_a_slice_is_written_as_exact_text_with_its_types(self) -> None:
        result = replace(
            run_result(),
            where="day is 2025-05-08 and batch is 3",
            slice={"batch": 3, "day": date(2025, 5, 8), "rate": 0.1},
        )

        run = result.to_dict()["run"]
        assert run["slice"] == {"batch": "3", "day": "2025-05-08", "rate": "0.1"}
        assert run["slice_types"] == {
            "batch": "integer",
            "day": "date",
            "rate": "float",
        }

    def test_a_selection_that_is_not_values_has_no_slice(self) -> None:
        result = replace(run_result(), where="day ≥ 2025-05-08", slice=None)

        assert result.slice is None
        run = result.to_dict()["run"]
        assert (run["slice"], run["slice_types"]) == (None, None)

    @pytest.mark.parametrize(
        ("where", "selected", "words"),
        [
            (None, {"day": date(2025, 5, 8)}, "a run of every row has the slice {}"),
            ("day ≥ 2025-05-08", {}, "a run of some rows has a slice of values"),
        ],
    )
    def test_the_slice_must_fit_where(
        self, where: str | None, selected: dict[str, Any], words: str
    ) -> None:
        with pytest.raises(ValueError, match=words):
            replace(run_result(), where=where, slice=selected)

    @pytest.mark.parametrize("selected", [{"day": None}, {"": 1}, {"day": [1]}])
    def test_a_slice_holds_columns_and_scalars(self, selected: dict[Any, Any]) -> None:
        with pytest.raises(TypeError, match="slice"):
            replace(run_result(), where="day is 1", slice=selected)

    def test_a_slice_cannot_be_changed(self) -> None:
        result = replace(run_result(), where="day is 1", slice={"day": 1})

        with pytest.raises(TypeError):
            result.slice["day"] = 2  # type: ignore[index]

    def test_labels_are_kept_sorted_by_name_and_cannot_be_changed(self) -> None:
        result = replace(run_result(), labels={"pipeline": "daily", "commit": "a1"})

        assert list(result.labels.items()) == [("commit", "a1"), ("pipeline", "daily")]
        with pytest.raises(TypeError):
            result.labels["commit"] = "b2"  # type: ignore[index]

    def test_a_run_without_labels_has_none(self) -> None:
        assert run_result().labels == {}
        assert run_result().to_dict()["run"]["labels"] == {}

    def test_labels_must_be_text(self) -> None:
        with pytest.raises(TypeError, match=r"labels\['pipeline'\]"):
            replace(run_result(), labels={"pipeline": 7})  # type: ignore[dict-item]

    def test_engine_jobs_are_written_in_order_with_their_run_and_position(
        self,
    ) -> None:
        jobs = (EngineJob(Step.READ, "q-2"), EngineJob(Step.COMPUTE, "q-1"))
        result = replace(run_result(), engine_jobs=list(jobs))  # type: ignore[arg-type]

        assert result.engine_jobs == jobs
        assert result.to_dict()["engine_jobs"] == [
            {"run_id": "run-1", "position": 0, "step": "read", "job_id": "q-2"},
            {"run_id": "run-1", "position": 1, "step": "compute", "job_id": "q-1"},
        ]

    def test_engine_jobs_must_be_engine_jobs(self) -> None:
        with pytest.raises(TypeError, match="EngineJob"):
            replace(run_result(), engine_jobs=("q-1",))  # type: ignore[arg-type]

    def test_duration_is_time_between_start_and_finish(self) -> None:
        assert run_result().duration == timedelta(seconds=1.5)

    def test_to_dict_is_the_versioned_json_document(self) -> None:
        # Pins the whole shape: a change here must also decide whether
        # schema_version changes (see RunResult.to_dict).
        eastern = timezone(timedelta(hours=-4))
        result = replace(
            run_result(
                check(Status.FAILED),
                started_at=STARTED.astimezone(eastern),
                finished_at=FINISHED.astimezone(eastern),
            ),
            labels={"pipeline": "daily"},
            engine_jobs=(EngineJob(Step.COMPUTE, "job-1"),),
        )

        data = json.loads(json.dumps(result.to_dict(), allow_nan=False))

        assert list(data) == [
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
        assert data == {
            "schema_version": 1,
            "check_definitions": [
                {
                    "check_version": NOT_NULL_VERSION,
                    "rule_type": "not_null",
                    "revision": 1,
                    "definition": json.loads(RESULT_BODY),
                }
            ],
            "run": {
                "run_id": "run-1",
                "suite": "business_licences",
                "suite_version": NOT_NULL_SUITE_VERSION,
                "dataset": "licences",
                "where": None,
                "labels": {"pipeline": "daily"},
                "slice": {},
                "slice_types": {},
                "runtime": "polars",
                "quollara_version": "0.1.0",
                "started_at": "2026-10-19T10:00:00-04:00",
                "finished_at": "2026-10-19T10:00:01.500000-04:00",
                "rows_read": 160039,
                "status": "failed",
                "error": None,
                "missing": {"kinds": ["not_a_number"], "columns": {}},
                "source_name": None,
                "source_kind": None,
                "source_taken_at": None,
                "source_data_as_of": None,
                "source_modified_at": None,
                "source_fingerprint_kind": None,
                "source_fingerprint": None,
                "source_fingerprint_covers": None,
                "source_consistency": None,
                "source_details": {},
                "engine_version": None,
                "delivery_key": None,
                "delivery_version": None,
                "delivery_status": None,
                "delivery_looked_at": None,
                "delivery_rows": None,
                "delivery_written_at": None,
                "delivery_data_version": None,
                "delivery_parameters": None,
                "delivery_parameter_types": None,
            },
            "delivery_steps": [],
            "source_files": [],
            "source_columns": [],
            "schema_mismatches": [],
            "delivery_definition": None,
            "warnings": [],
            "engine_jobs": [
                {"run_id": "run-1", "position": 0, "step": "compute", "job_id": "job-1"}
            ],
            "checks": [
                {
                    "run_id": "run-1",
                    "position": 0,
                    "check_id": "not_null:a",
                    "rule_type": "not_null",
                    "check_version": NOT_NULL_VERSION,
                    "description": "a has no null values",
                    "statement": "a has no null values",
                    "columns": ["a"],
                    "severity": "error",
                    "status": "failed",
                    "observed": None,
                    "observed_type": None,
                    "unit": None,
                    "required_minimum": None,
                    "required_minimum_type": None,
                    "required_maximum": None,
                    "required_maximum_type": None,
                    "applies_to": 0,
                    "passing": None,
                    "failing": None,
                    "skipped": None,
                    "invalid": 0,
                    "missing_columns": [],
                    "invalid_columns": [],
                    "message": None,
                    "stopped_by": None,
                    "error": None,
                }
            ],
        }
        assert list(data["run"]) == [
            *list(data["run"])[:16],
            *[key for key in data["run"] if key.startswith(("source_", "engine"))],
            *[key for key in data["run"] if key.startswith("delivery_")],
        ]

    @pytest.mark.parametrize("naive", ["started_at", "finished_at"])
    def test_naive_timestamps_are_rejected(self, naive: str) -> None:
        timestamps = {"started_at": STARTED, "finished_at": FINISHED}
        timestamps[naive] = timestamps[naive].replace(tzinfo=None)

        with pytest.raises(ValueError, match=f"{naive} must be timezone-aware"):
            run_result(
                started_at=timestamps["started_at"],
                finished_at=timestamps["finished_at"],
            )

    def test_finish_before_start_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="earlier than started_at"):
            run_result(started_at=FINISHED, finished_at=STARTED)

    def test_check_is_found_by_id_or_by_anything_with_a_check_id(self) -> None:
        result = run_result(
            check(Status.PASSED, "licence_present"), check(Status.FAILED)
        )

        assert result.check("not_null:a").status is Status.FAILED
        assert result.check(RuleLike("licence_present")).status is Status.PASSED

    def test_unknown_check_raises_key_error_listing_the_ids(self) -> None:
        result = run_result(
            check(Status.PASSED, "licence_present"), check(Status.FAILED)
        )

        with pytest.raises(KeyError, match="no check 'phone' in this run") as excinfo:
            result.check("phone")

        assert "checks: 'licence_present', 'not_null:a'" in str(excinfo.value)

    @pytest.mark.parametrize("step", RUN_STEPS, ids=str)
    def test_a_run_error_fails_the_run_whatever_its_checks(self, step: Step) -> None:
        checked = check(Status.PASSED if step.checks_ran else Status.NOT_RUN)
        result = run_result(checked, error=problem(step))

        assert result.status is Status.ERROR
        assert not result.passed
        assert result.status_counts[Status.ERROR] == 0
        assert result.to_dict()["run"]["error"] == {
            "step": step.value,
            "type": "not_found",
            "raised_by": "File",
            "cause": "FileNotFoundError",
            "engine_code": None,
            "message": UNREADABLE,
            "details": {},
        }
        with pytest.raises(ChecksFailedError, match="no such file") as excinfo:
            result.raise_for_failures()
        assert excinfo.value.result is result

    def test_warnings_are_recorded_but_do_not_change_the_status(self) -> None:
        warning = problem(Step.CLEAN_UP, "Could not clean up after the checks.")

        result = run_result(check(Status.PASSED), warnings=(warning,))

        assert result.status is Status.PASSED
        assert result.to_dict()["warnings"] == [
            {"run_id": "run-1", "position": 0, **warning.to_dict()}
        ]

    @pytest.mark.parametrize(
        ("status", "error", "message"),
        [
            (Status.NOT_RUN, None, "a check did not run, but the run did not stop"),
            (
                Status.NOT_RUN,
                problem(Step.CLEAN_UP),
                "a check did not run, but the run did not stop",
            ),
            (
                Status.PASSED,
                problem(Step.READ),
                "the run stopped before its checks, but a check ran",
            ),
            (
                Status.FAILED,
                problem(Step.COMPUTE),
                "the run stopped before its checks, but a check ran",
            ),
        ],
        ids=["no error", "after the checks", "while reading", "while computing"],
    )
    def test_checks_must_agree_with_where_the_run_stopped(
        self, status: Status, error: ErrorInfo | None, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            run_result(check(status), error=error)

    @pytest.mark.parametrize(
        "stopped",
        [{"error": problem(Step.DECIDE)}, {"warnings": (problem(Step.DECIDE),)}],
        ids=["error", "warning"],
    )
    def test_a_run_never_stops_where_only_a_check_can(
        self, stopped: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="only a check stops at decide"):
            run_result(check(Status.PASSED), **stopped)

    def test_raise_for_failures_names_the_checks_then_the_run_error(self) -> None:
        result = run_result(check(Status.NOT_RUN), error=problem(Step.READ))

        with pytest.raises(ChecksFailedError) as excinfo:
            result.raise_for_failures()
        assert str(excinfo.value) == (
            "suite 'business_licences' did not pass: 1 of 1 checks did not pass: "
            "not_null:a (not_run); Could not read dataset 'licences': no such "
            "file. No check ran."
        )


class TestEngineJob:
    def test_to_dict_names_the_step_and_the_id(self) -> None:
        job = EngineJob(Step.LOAD_FAILING_ROWS, "20261030_232054_00081_jtzu2")

        assert job.to_dict() == {
            "step": "load_failing_rows",
            "job_id": "20261030_232054_00081_jtzu2",
        }

    def test_work_is_never_sent_at_decide(self) -> None:
        with pytest.raises(ValueError, match="never at decide"):
            EngineJob(Step.DECIDE, "q-1")

    @pytest.mark.parametrize(
        ("job_id", "error"), [("", ValueError), (3, TypeError), (None, TypeError)]
    )
    def test_the_id_is_text(self, job_id: object, error: type[Exception]) -> None:
        with pytest.raises(error, match="job ID"):
            EngineJob(Step.COMPUTE, job_id)  # type: ignore[arg-type]


class TestCheckedLabels:
    def test_gives_each_label_in_the_order_given(self) -> None:
        assert checked_labels({"pipeline": "daily", "commit": ""}) == [
            ("pipeline", "daily"),
            ("commit", ""),
        ]

    def test_a_text_subclass_is_kept_as_plain_text(self) -> None:
        class Name(str):
            pass

        [(name, value)] = checked_labels({Name("team"): Name("data")})

        assert (type(name), type(value)) == (str, str)
        assert (name, value) == ("team", "data")

    @pytest.mark.parametrize(
        ("labels", "error", "message"),
        [
            ([("team", "data")], TypeError, "labels must map names to text, got list"),
            ({1: "PRIVATE"}, TypeError, "labels: a name is of type int, not text"),
            ({"": "PRIVATE"}, ValueError, "labels: a name is empty"),
            (
                {"team": b"PRIVATE"},
                TypeError,
                r"labels\['team'\] is of type bytes, not text",
            ),
        ],
        ids=["not a mapping", "name not text", "empty name", "value not text"],
    )
    def test_refuses_what_is_not_text_without_quoting_values(
        self, labels: object, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message) as caught:
            checked_labels(labels)
        assert "PRIVATE" not in str(caught.value)


class TestStep:
    def test_the_checks_ran_only_once_they_were_computed(self) -> None:
        assert {step for step in Step if step.checks_ran} == {
            Step.LOAD_FAILING_ROWS,
            Step.CLEAN_UP,
        }


class TestErrorInfo:
    def test_to_dict_is_plain_json(self) -> None:
        error = ErrorInfo(
            Step.COMPUTE,
            ErrorType.LIMIT_EXCEEDED,
            "BigQueryTable",
            "Could not compute the checks: over the byte cap. No check ran.",
            cause="google.api_core.exceptions.InternalServerError",
            engine_code="bytesBilledLimitExceeded",
            details={"job_id": "j1", "maximum_bytes_billed": 1048576},
        )

        assert json.loads(json.dumps(error.to_dict(), allow_nan=False)) == {
            "step": "compute",
            "type": "limit_exceeded",
            "raised_by": "BigQueryTable",
            "cause": "google.api_core.exceptions.InternalServerError",
            "engine_code": "bytesBilledLimitExceeded",
            "message": "Could not compute the checks: over the byte cap. No check ran.",
            "details": {"job_id": "j1", "maximum_bytes_billed": 1048576},
        }

    def test_details_are_a_copy_that_cannot_change(self) -> None:
        details: dict[str, Detail] = {"job_id": "j1"}
        error = ErrorInfo(
            Step.COMPUTE, ErrorType.UNKNOWN, "BigQueryTable", "m", details=details
        )

        details["job_id"] = "j2"

        assert error.details == {"job_id": "j1"}
        with pytest.raises(TypeError):
            error.details["job_id"] = "j3"  # type: ignore[index]


class TestSourceFile:
    def test_records_the_file_and_its_digest(self) -> None:
        found = SourceFile("/a.csv", 10, LOOKED_AT, "a" * 64)

        assert found.to_dict() == {
            "location": "/a.csv",
            "size": 10,
            "modified_at": "2026-11-12T06:00:04+00:00",
            "sha256": "a" * 64,
        }

    @pytest.mark.parametrize(
        ("location", "size", "modified_at", "sha256", "message"),
        [
            ("", None, None, None, "must not be empty"),
            ("/a", -1, None, None, "must not be negative"),
            ("/a", None, datetime(2026, 11, 12), None, "timezone-aware"),
            ("/a", None, None, "A" * 64, "64 lowercase hexadecimal"),
            ("/a", None, None, "a" * 63, "64 lowercase hexadecimal"),
        ],
    )
    def test_refuses_impossible_facts(
        self,
        location: str,
        size: int | None,
        modified_at: datetime | None,
        sha256: str | None,
        message: str,
    ) -> None:
        with pytest.raises(ValueError, match=message):
            SourceFile(location, size, modified_at, sha256)


class TestColumn:
    def test_records_its_name_position_and_type(self) -> None:
        assert Column("a", 1, "int64").to_dict() == {
            "column_name": "a",
            "ordinal_position": 1,
            "data_type": "int64",
        }

    @pytest.mark.parametrize(
        ("column", "error"),
        [
            (("", 1, "int64"), ValueError),
            (("a", 1, ""), ValueError),
            (("a", 0, "int64"), ValueError),
            (("a", True, "int64"), TypeError),
        ],
    )
    def test_refuses_impossible_columns(
        self, column: tuple[Any, ...], error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            Column(*column)


class TestDeliveryStep:
    @pytest.mark.parametrize("status", [Status.WARNED, Status.ERROR])
    def test_is_passed_failed_or_not_run(self, status: Status) -> None:
        with pytest.raises(ValueError, match="passed, failed or not run"):
            DeliveryStep(status, "a is there")

    def test_says_what_it_expects(self) -> None:
        with pytest.raises(ValueError, match="says what it expects"):
            DeliveryStep(Status.PASSED, "")

    def test_a_failure_says_why_as_a_code(self) -> None:
        with pytest.raises(ValueError, match="says why, as a reason code"):
            DeliveryStep(Status.FAILED, "a is there", "no file /a")
        with pytest.raises(ValueError, match="says why, as a reason code"):
            DeliveryStep(Status.PASSED, "a is there", reason="file_missing")
        with pytest.raises(ValueError, match="snake_case"):
            DeliveryStep(Status.FAILED, "a is there", "no file", reason="File missing")

    def test_a_step_not_decided_says_what_stopped_it(self) -> None:
        with pytest.raises(ValueError, match="says what stopped it"):
            DeliveryStep(Status.NOT_RUN, "a can be read")
        with pytest.raises(ValueError, match="says what stopped it"):
            DeliveryStep(Status.PASSED, "a can be read", stopped_by="run")
        with pytest.raises(ValueError, match="stopped_by is one of"):
            DeliveryStep(Status.NOT_RUN, "a can be read", stopped_by="checks")  # type: ignore[arg-type]

    def test_has_details_only_when_it_failed(self) -> None:
        with pytest.raises(ValueError, match="details only when it failed"):
            DeliveryStep(Status.PASSED, "a has rows", details={"rows": 0})


class TestDeliveryDefinition:
    def test_version_is_the_hash_of_the_declaration_as_recorded(self) -> None:
        recorded = {
            key: value
            for key, value in DEFINITION.to_dict().items()
            if key != "delivery_version"
        }
        text = json.dumps(recorded, sort_keys=True, separators=(",", ":"))

        assert DEFINITION.version == hashlib.sha256(text.encode()).hexdigest()
        assert DEFINITION.version != replace(DEFINITION, order="any").version

    def test_records_the_declaration(self) -> None:
        assert DEFINITION.to_dict() == {
            "delivery_version": DEFINITION.version,
            "adapter": "file_partition",
            "adapter_version": "1",
            "min_rows": 1,
            "order": "exact",
            "extra": "fail",
            "expected_columns": [
                {
                    "column_name": "account_id",
                    "ordinal_position": 1,
                    "data_type": "string",
                },
                {
                    "column_name": "quantity",
                    "ordinal_position": 2,
                    "data_type": "int64",
                },
            ],
        }

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"adapter": ""}, "must not be empty"),
            ({"min_rows": -1}, "must not be negative"),
            ({"order": None}, "given with expected columns"),
            ({"expected_columns": (), "order": None, "extra": None}, None),
            ({"expected_columns": ()}, "given with expected columns"),
            ({"order": "strict"}, "'exact' or 'any'"),
            ({"extra": "no"}, "'fail' or 'allow'"),
            ({"expected_columns": (Column("a", 2, "int64"),)}, "numbered 1, 2"),
        ],
    )
    def test_refuses_impossible_declarations(
        self, changes: dict[str, Any], message: str | None
    ) -> None:
        if message is None:
            assert replace(DEFINITION, **changes).expected_columns == ()
            return
        with pytest.raises(ValueError, match=message):
            replace(DEFINITION, **changes)


class TestSchemaMismatch:
    def test_records_its_facts(self) -> None:
        mismatch = SchemaMismatch(
            "column_values_invalid",
            "quantity: 3 of 9 values are not a valid int64",
            "quantity",
            expected="int64",
            invalid=3,
            values=9,
        )

        assert mismatch.to_dict() == {
            "kind": "column_values_invalid",
            "column_name": "quantity",
            "expected": "int64",
            "observed": None,
            "invalid": 3,
            "values": 9,
            "message": "quantity: 3 of 9 values are not a valid int64",
        }

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            (("column_gone", "x", "a"), "kind is one of"),
            (("column_missing", "", "a"), "says what differs"),
            (("column_missing", "missing column a", None), "names its column"),
            (("columns_out_of_order", "x", "a"), "names its column"),
            (("column_values_invalid", "x", "a"), "counts of invalid values"),
        ],
    )
    def test_its_fields_fit_its_kind(
        self, arguments: tuple[Any, ...], message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            SchemaMismatch(*arguments)

    def test_counts_only_invalid_values_from_1_up_to_the_values(self) -> None:
        with pytest.raises(ValueError, match="counts of invalid values"):
            SchemaMismatch("column_missing", "x", "a", invalid=1, values=2)
        with pytest.raises(ValueError, match="from 1 up to the values"):
            SchemaMismatch("column_values_invalid", "x", "a", invalid=3, values=2)


def schema_failed() -> DeliveryResult:
    mismatch = SchemaMismatch("column_missing", "missing column quantity", "quantity")
    return replace(
        delivered(),
        expected_schema=DeliveryStep(
            Status.FAILED,
            STATED["expected_schema"],
            mismatch.message,
            reason="columns_mismatch",
        ),
        rows=stopped("rows", "expected_schema", "the delivery is not as expected"),
        schema_mismatches=(mismatch,),
        observed_rows=5,
    )


class TestDeliveryResult:
    def test_passes_when_every_step_passed(self) -> None:
        result = delivered()

        assert result.status is Status.PASSED
        assert result.problem is None
        assert result.failed_step is None

    def test_fails_when_one_failed_and_says_which(self) -> None:
        result = not_there()

        assert result.status is Status.FAILED
        assert result.failed_step == "availability"
        assert result.problem == "the delivery is not there"

    def test_lists_its_steps_in_order(self) -> None:
        assert list(delivered().steps) == [
            "availability",
            "readable",
            "expected_schema",
            "rows",
        ]
        without = replace(
            delivered(),
            definition=DeliveryDefinition("file_partition", "1", 1),
            expected_schema=None,
        )
        assert list(without.steps) == ["availability", "readable", "rows"]

    @pytest.mark.parametrize(
        ("parameters", "key"),
        [
            ({}, None),
            ({"file_date": date(2026, 11, 12)}, "file_date=2026-11-12"),
            (
                {"region": "eu", "day": date(2026, 11, 12), "hour": 6},
                'day=2026-11-12/hour=6/region="eu"',
            ),
        ],
    )
    def test_its_key_is_the_parameters_sorted_by_name(
        self, parameters: dict[str, Any], key: str | None
    ) -> None:
        assert replace(delivered(), parameters=parameters).key == key

    @pytest.mark.parametrize(
        ("one", "other", "keys"),
        [
            pytest.param({"n": 1}, {"n": "1"}, ("n=1", 'n="1"'), id="number_and_text"),
            pytest.param(
                {"a": "b/b=c"},
                {"a": "b", "b": "c"},
                ('a="b/b=c"', 'a="b"/b="c"'),
                id="separators_in_text",
            ),
            pytest.param(
                {"a": 'say "hi"'},
                {"a": "say"},
                ('a="say \\"hi\\""', 'a="say"'),
                id="quotes_in_text",
            ),
        ],
    )
    def test_text_is_quoted_so_two_deliveries_never_share_a_key(
        self, one: dict[str, Any], other: dict[str, Any], keys: tuple[str, str]
    ) -> None:
        first = replace(delivered(), parameters=one).key
        second = replace(delivered(), parameters=other).key

        assert (first, second) == keys

    def test_a_failed_schema_has_its_mismatches_and_only_it(self) -> None:
        failed = schema_failed()

        assert failed.problem == "the delivery is not as expected"
        with pytest.raises(ValueError, match="has its mismatches"):
            replace(failed, schema_mismatches=())
        with pytest.raises(ValueError, match="has its mismatches"):
            replace(delivered(), schema_mismatches=failed.schema_mismatches)

    def test_has_an_expected_schema_step_exactly_with_expected_columns(self) -> None:
        with pytest.raises(ValueError, match="expected schema step"):
            replace(delivered(), expected_schema=None)
        with pytest.raises(ValueError, match="expected schema step"):
            replace(
                delivered(), definition=DeliveryDefinition("file_partition", "1", 1)
            )

    def test_is_decided_in_order(self) -> None:
        with pytest.raises(ValueError, match="decided in order"):
            replace(
                delivered(),
                availability=DeliveryStep(
                    Status.FAILED, "x", "no file", reason="file_missing"
                ),
            )

    def test_a_step_not_decided_is_stopped_by_the_step_that_failed(self) -> None:
        with pytest.raises(ValueError, match="stopped by the step that failed"):
            replace(not_there(), rows=stopped("rows", "run"))
        with pytest.raises(ValueError, match="stopped by the step that failed"):
            replace(
                delivered(),
                rows=stopped("rows", "availability"),
                observed_rows=None,
            )

    @pytest.mark.parametrize(("observed", "min_rows"), [(0, 1), (None, 1), (1, 2)])
    def test_rows_outcome_follows_from_the_counts(
        self, observed: int | None, min_rows: int
    ) -> None:
        with pytest.raises(ValueError, match="follow from the counts"):
            replace(
                delivered(),
                observed_rows=observed,
                definition=replace(DEFINITION, min_rows=min_rows),
            )

    def test_refuses_parameters_that_are_not_scalars(self) -> None:
        with pytest.raises(TypeError, match="must be scalars"):
            replace(delivered(), parameters={"day": [1]})  # type: ignore[dict-item]


class TestRunResultDelivery:
    def test_a_failed_delivery_fails_the_run_with_no_check_run(self) -> None:
        result = run_result(
            check(Status.NOT_RUN, stopped_by="availability"), delivery=not_there()
        )

        assert result.status is Status.FAILED
        assert not result.passed
        with pytest.raises(
            ChecksFailedError, match="the delivery is not there; 1 of 1"
        ):
            result.raise_for_failures()
        assert result.to_dict()["run"]["delivery_status"] == "failed"

    def test_no_check_runs_on_a_delivery_that_failed(self) -> None:
        with pytest.raises(ValueError, match="a check ran on a delivery that failed"):
            run_result(check(Status.PASSED), delivery=not_there())

    def test_a_check_not_run_is_stopped_by_the_step_that_failed(self) -> None:
        with pytest.raises(ValueError, match="says what stopped it"):
            run_result(check(Status.NOT_RUN), delivery=not_there())
        with pytest.raises(ValueError, match="says what stopped it"):
            run_result(
                check(Status.NOT_RUN, stopped_by="readable"),
                delivery=delivered(),
                error=problem(Step.READ),
            )

    def test_every_check_runs_on_a_delivery_that_passed(self) -> None:
        result = run_result(check(Status.PASSED), delivery=delivered())

        assert result.status is Status.PASSED
        with pytest.raises(ValueError, match="did not run, but the run did not stop"):
            run_result(check(Status.NOT_RUN), delivery=delivered())

    def test_checks_never_run_on_a_delivery_not_decided(self) -> None:
        undecided = replace(
            delivered(),
            availability=stopped("availability", "run"),
            readable=stopped("readable", "run"),
            expected_schema=stopped("expected_schema", "run"),
            rows=stopped("rows", "run"),
            observed_rows=None,
        )

        with pytest.raises(ValueError, match="delivery that was not decided"):
            run_result(check(Status.PASSED), delivery=undecided)
        result = run_result(
            check(Status.NOT_RUN), delivery=undecided, error=problem(Step.READ)
        )
        assert result.status is Status.ERROR

    def test_without_a_delivery_the_record_has_none_of_its_parts(self) -> None:
        data = run_result().to_dict()

        assert data["delivery_steps"] == data["schema_mismatches"] == []
        assert data["delivery_definition"] is None
        assert data["run"]["delivery_key"] is None

    def test_the_record_holds_the_delivery_as_lines_and_a_definition(self) -> None:
        result = run_result(
            check(Status.PASSED), delivery=delivered(rows=3), source=read_source()
        )

        data = json.loads(json.dumps(result.to_dict()))

        run = data["run"]
        assert {k: v for k, v in run.items() if k.startswith("delivery_")} == {
            "delivery_key": "file_date=2026-11-12",
            "delivery_version": DEFINITION.version,
            "delivery_status": "passed",
            "delivery_looked_at": "2026-11-12T06:00:04+00:00",
            "delivery_rows": 3,
            "delivery_written_at": "2026-11-12T05:41:09+00:00",
            "delivery_data_version": "sha256:" + "c" * 64,
            "delivery_parameters": {"file_date": "2026-11-12"},
            "delivery_parameter_types": {"file_date": "date"},
        }
        assert data["delivery_steps"][0] == {
            "run_id": "run-1",
            "step": "availability",
            "status": "passed",
            "reason": None,
            "stopped_by": None,
            "statement": "holdings has files where file_date is 2026-11-12",
            "message": None,
            "details": {},
        }
        assert [step["step"] for step in data["delivery_steps"]] == [
            "availability",
            "readable",
            "expected_schema",
            "rows",
        ]
        assert data["delivery_definition"] == DEFINITION.to_dict()
        assert data["source_files"] == [{"run_id": "run-1", **FILE.to_dict()}]
        assert data["source_columns"] == [
            {"run_id": "run-1", **column.to_dict()} for column in COLUMNS
        ]

    def test_the_record_holds_each_mismatch_and_what_stopped_each_step(
        self,
    ) -> None:
        result = run_result(
            check(Status.NOT_RUN, stopped_by="expected_schema"),
            delivery=schema_failed(),
            source=read_source(),
        )

        data = result.to_dict()

        assert data["schema_mismatches"] == [
            {
                "run_id": "run-1",
                "kind": "column_missing",
                "column_name": "quantity",
                "expected": None,
                "observed": None,
                "invalid": None,
                "values": None,
                "message": "missing column quantity",
            }
        ]
        steps = {step["step"]: step for step in data["delivery_steps"]}
        assert steps["expected_schema"]["reason"] == "columns_mismatch"
        assert steps["rows"]["stopped_by"] == "expected_schema"
        assert data["checks"][0]["stopped_by"] == "expected_schema"

    def test_a_source_looked_at_lists_the_files_found_without_digests(self) -> None:
        found = replace(FILE, sha256=None)
        result = run_result(
            check(Status.NOT_RUN, stopped_by="availability"),
            delivery=not_there(),
            source=looked_source(found),
        )

        data = result.to_dict()

        assert data["run"]["source_name"] == "/landing/holdings/file_date=2026-11-12/"
        assert data["run"]["source_taken_at"] is None
        assert data["source_files"] == [{"run_id": "run-1", **found.to_dict()}]
        assert data["source_columns"] == []
