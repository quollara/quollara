import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from html import escape
from typing import Any

import pytest
from support.deliveries import (
    DEFINITION,
    FILE,
    STATED,
    delivered,
    looked_source,
    not_there,
    read_source,
    stopped,
)
from support.records import document
from support.text_report import lines, section

import quollara as qa
from quollara.core.errors import ErrorType
from quollara.core.result import (
    DeliveryStep,
    EngineJob,
    Requirement,
    SchemaMismatch,
    SourceInfo,
    Status,
    Step,
)
from quollara.report._view import view

from .html_tree import parse
from .results import (
    RUN_ID,
    RUN_STEPS,
    STARTED,
    check,
    errored,
    not_run,
    problem,
    run_result,
)

REASON = "could not write <orders> & requests"
ROUNDING_NOTE = (
    "Differs from the required value only after the 15th digit, which "
    "floating-point rounding can change. To allow for rounding, give "
    "the check a tolerance."
)


class TestView:
    def test_known_suite_version_is_short_in_human_reports_and_full_in_json(
        self,
    ) -> None:
        from support.definitions import SUITE_VERSION

        saved = document()
        assert SUITE_VERSION.startswith("3f26c43d7e85")
        assert (
            section(qa.report.to_text(saved), "Summary")["Suite version"]
            == "3f26c43d7e85"
        )
        assert "3f26c43d7e85" in qa.report.to_html(saved)
        assert SUITE_VERSION not in qa.report.to_html(saved)
        assert (
            json.loads(qa.report.to_json(saved))["run"]["suite_version"]
            == SUITE_VERSION
        )

    @pytest.mark.parametrize("renderer", [qa.report.to_html, qa.report.to_text])
    def test_missing_versions_are_refused_before_rendering(
        self, renderer: Callable[[dict[str, Any]], str]
    ) -> None:
        saved = document()
        saved["checks"][0]["check_version"] = None
        with pytest.raises(ValueError, match="check_version"):
            renderer(saved)

    @pytest.mark.parametrize(
        ("maximum", "required_text"),
        [
            (0.30000000000000004, "≤ 0.30000000000000004"),
            (10**20, "≤ 100000000000000000000"),
        ],
    )
    def test_precise_bounds_keep_other_numbers_compact_without_changing_json(
        self, maximum: int | float, required_text: str
    ) -> None:
        result = run_result(
            check(
                "average_total",
                observed=0.1,
                required=Requirement(maximum=maximum),
                unit=None,
                failing=None,
            )
        )

        root, _ = parse(qa.report.to_html(result))

        assert [cell.text for cell in root.all("td", "qa-num")] == [
            "0.1",
            required_text,
            "—",
        ]
        recorded = json.loads(qa.report.to_json(result))["checks"][0]
        assert recorded["observed"] == "0.1"
        assert recorded["required_minimum"] is None
        assert recorded["required_maximum"] == str(maximum)
        assert recorded["status"] == "passed"

    @pytest.mark.parametrize("status", [Status.FAILED, Status.WARNED])
    def test_a_rounding_miss_gets_a_note_in_human_reports_only(
        self, status: Status
    ) -> None:
        result = run_result(
            check(
                "average_total",
                status,
                description="average order total is 61800666026.49",
                observed=61800666026.48999,
                required=Requirement(61800666026.49, 61800666026.49),
                unit=None,
                failing=None,
            )
        )

        assert qa.report.to_text(result, width=1000).count(ROUNDING_NOTE) == 1
        assert qa.report.to_html(result).count(ROUNDING_NOTE) == 1
        document = json.loads(qa.report.to_json(result))
        assert "rounding" not in qa.report.to_json(result)
        assert document["checks"][0]["message"] is None
        assert document["checks"][0]["status"] == status.value
        assert document["checks"][0]["observed"] == "61800666026.48999"

    @pytest.mark.parametrize(
        ("status", "observed"),
        [
            (Status.PASSED, 61800666026.48999),
            (Status.FAILED, 61800666026.49),
            (Status.FAILED, 61800666025.0),
            (Status.ERROR, 61800666026.48999),
            (Status.NOT_RUN, 61800666026.48999),
        ],
    )
    def test_other_outcomes_do_not_get_a_rounding_note(
        self, status: Status, observed: float
    ) -> None:
        checked = check(
            "average_total",
            observed=observed,
            required=Requirement(61800666026.49),
            unit=None,
        )
        # A check that did not decide counts nothing.
        decided = status in (Status.PASSED, Status.FAILED)
        checked = replace(
            checked,
            status=status,
            error=errored().error if status is Status.ERROR else None,
            applies_to=checked.applies_to if decided else None,
            passing=checked.passing if decided else None,
            failing=checked.failing if decided else None,
            skipped=checked.skipped if decided else None,
            stopped_by="run" if status is Status.NOT_RUN else None,
        )
        stopped = problem(Step.COMPUTE) if status is Status.NOT_RUN else None
        result = run_result(checked, error=stopped)

        assert "rounding" not in qa.report.to_text(result, width=1000)
        assert "rounding" not in qa.report.to_html(result)

    @pytest.mark.parametrize("step", RUN_STEPS, ids=str)
    def test_run_errors_are_shown_even_with_no_checks(self, step: Step) -> None:
        result = run_result(error=problem(step, REASON))

        assert qa.report.to_text(result, width=1000).count(REASON) == 1
        assert qa.report.to_html(result).count(escape(REASON)) == 1
        document = json.loads(qa.report.to_json(result))
        assert document["run"]["error"]["message"] == REASON
        assert document["run"]["status"] == "error"

    @pytest.mark.parametrize(
        ("step", "shown_in", "not_in"),
        [
            (Step.READ, "Data", "Run"),
            (Step.COMPUTE, "Run", "Data"),
            (Step.LOAD_FAILING_ROWS, "Run", "Data"),
            (Step.CLEAN_UP, "Run", "Data"),
        ],
        ids=str,
    )
    def test_a_problem_is_shown_once_in_the_section_of_its_step(
        self, step: Step, shown_in: str, not_in: str
    ) -> None:
        error = problem(
            step,
            "Could not load the failing rows: SQLite could not send them "
            "(ConnectionError). Run again. The checks' results are kept.",
            error_type=ErrorType.UNAVAILABLE,
            raised_by="SQLiteRuntime",
            cause="ConnectionError",
        )
        checks = (check(),) if step.checks_ran else (not_run("not_null:order_id"),)

        text = qa.report.to_text(run_result(*checks, error=error), width=1000)

        shown = section(text, shown_in)
        assert (
            shown["Error"],
            shown["Error type"],
            shown["Raised by"],
            shown["Cause"],
        ) == (error.message, "unavailable", "SQLiteRuntime", "ConnectionError")
        assert "Error" not in section(text, not_in)
        assert text.count(error.message) == 1

    def test_warnings_follow_the_error_with_the_same_lines(self) -> None:
        error = problem(Step.LOAD_FAILING_ROWS, "Could not load the failing rows.")
        warning = problem(
            Step.CLEAN_UP,
            "Could not clean up after the checks: could not end the read.",
            error_type=ErrorType.UNKNOWN,
            raised_by="SQLiteDataset",
            cause=None,
        )

        text = qa.report.to_text(
            run_result(check(), error=error, warnings=(warning,)), width=1000
        )

        lines = text.splitlines()
        run = lines[lines.index("Run") + 1 :]
        labels = [re.split(r" {2,}", line.strip())[0] for line in run]
        assert labels[labels.index("Error") :][:7] == [
            "Error",
            "Error type",
            "Raised by",
            "Cause",
            "Warning",
            "Warning type",
            "Raised by",
        ]
        assert section(text, "Run")["Warning"] == warning.message

    def test_snapshot_details_are_shown_in_every_format_and_escaped_in_html(
        self,
    ) -> None:
        result = run_result(
            check(),
            source=SourceInfo(
                name="requests.zip",
                taken_at=STARTED,
                details={"member": "<requests>.csv", "encoding": "cp1252"},
            ),
        )

        text = qa.report.to_text(result)
        assert "Source member" in text
        assert "<requests>.csv" in text
        assert "Source encoding" in text
        assert "cp1252" in text
        html = qa.report.to_html(result)
        assert "&lt;requests&gt;.csv" in html
        assert "<requests>.csv" not in html
        assert json.loads(qa.report.to_json(result))["run"]["source_details"] == {
            "member": "<requests>.csv",
            "encoding": "cp1252",
        }

    def test_data_time_coverage_and_engine_are_named_once_in_every_format(self) -> None:
        snapshot = SourceInfo(
            name="bigquery://p.d.t",
            kind=qa.SourceKind.TABLE,
            taken_at=STARTED,
            data_as_of=STARTED - timedelta(seconds=3),
            fingerprint_kind=qa.FingerprintKind.ETAG,
            fingerprint="Ab<token>&",
            fingerprint_covers=qa.FingerprintCovers.TABLE_METADATA,
            consistency=qa.Consistency.TIME_TRAVEL,
            engine_version="<16.0>",
        )
        result = run_result(check(), source=snapshot)

        text = qa.report.to_text(result, width=200)
        assert section(text, "Data") == {
            "Dataset": "orders",
            "Source": "bigquery://p.d.t",
            "Source kind": "table",
            "Data as of": "2026-10-19T14:03:04+00:00",
            "Read completed": "2026-10-19T14:03:07+00:00",
            "Fingerprint": "etag Ab<token>& (table metadata)",
            "Consistency": "time travel",
            "Engine version": "<16.0>",
            "Missing": "no value, or not a number",
        }
        html = qa.report.to_html(result)
        for label in (
            "Data as of",
            "Read completed",
            "Fingerprint",
            "Consistency",
            "Engine version",
        ):
            assert html.count(f"<dt>{label}</dt>") == 1
        assert "etag Ab&lt;token&gt;&amp; (table metadata)" in html
        assert "&lt;16.0&gt;" in html
        assert "Ab<token>" not in html

    @pytest.mark.parametrize(
        ("kind", "shown"),
        [
            (qa.FingerprintKind.ICEBERG_SNAPSHOT, "iceberg snapshot"),
            (qa.FingerprintKind.DELTA_VERSION, "delta version"),
        ],
    )
    def test_version_tokens_keep_their_kind_in_plain_words(
        self, kind: qa.FingerprintKind, shown: str
    ) -> None:
        result = run_result(
            check(),
            source=SourceInfo(
                name="trino://catalog/schema/table",
                taken_at=STARTED,
                fingerprint_kind=kind,
                fingerprint="00123",
                fingerprint_covers=qa.FingerprintCovers.TABLE,
            ),
        )

        data = section(qa.report.to_text(result), "Data")
        assert data["Fingerprint"] == f"{shown} 00123 (table)"
        assert f"{shown} 00123 (table)" in qa.report.to_html(result)
        assert (
            json.loads(qa.report.to_json(result))["run"]["source_fingerprint"]
            == "00123"
        )

    def test_times_within_one_second_are_shown_once_and_kept_exactly(self) -> None:
        result = run_result(
            check(),
            source=SourceInfo(
                name="orders.csv",
                taken_at=STARTED.replace(microsecond=500000),
                data_as_of=STARTED.replace(microsecond=100000),
            ),
        )

        data = section(qa.report.to_text(result), "Data")
        assert data["Data as of"] == "2026-10-19T14:03:07+00:00"
        assert "Read completed" not in data
        assert "<dt>Read completed</dt>" not in qa.report.to_html(result)
        run = json.loads(qa.report.to_json(result))["run"]
        assert run["source_data_as_of"] == "2026-10-19T14:03:07.100000+00:00"
        assert run["source_taken_at"] == "2026-10-19T14:03:07.500000+00:00"

    def test_the_same_data_and_completion_time_is_shown_once(self) -> None:
        result = run_result(
            check(),
            source=SourceInfo(
                name="in-memory Table",
                kind=qa.SourceKind.IN_MEMORY,
                taken_at=STARTED,
                data_as_of=STARTED,
                consistency=qa.Consistency.SHARED_MEMORY,
            ),
        )

        data = section(qa.report.to_text(result), "Data")
        assert data["Data as of"] == "2026-10-19T14:03:07+00:00"
        assert "Read completed" not in data
        assert data["Consistency"] == "shared memory"
        assert "<dt>Read completed</dt>" not in qa.report.to_html(result)

    def test_the_rows_a_suite_checked_follow_the_dataset_in_every_format(
        self,
    ) -> None:
        result = replace(
            run_result(check()), where="status is '<paid>'", slice={"status": "<paid>"}
        )

        data = section(qa.report.to_text(result), "Data")
        assert list(data.items())[:2] == [
            ("Dataset", "orders"),
            ("Rows", "where status is '<paid>'"),
        ]
        rows = escape("where status is '<paid>'")
        html = qa.report.to_html(result)
        assert f"<dt>Dataset</dt><dd>orders</dd><dt>Rows</dt><dd>{rows}</dd>" in html
        saved = json.loads(qa.report.to_json(result))
        assert saved["run"]["where"] == "status is '<paid>'"

    def test_labels_follow_the_run_id_and_engine_jobs_stay_in_the_record(
        self,
    ) -> None:
        result = replace(
            run_result(check()),
            labels={"pipeline": "<daily>", "commit": "a1b2c3d"},
            engine_jobs=(EngineJob(Step.COMPUTE, "20261030_232054_00081_jtzu2"),),
        )

        run = section(qa.report.to_text(result), "Run")
        assert list(run.items())[:3] == [
            ("Run ID", RUN_ID),
            ("Label commit", "a1b2c3d"),
            ("Label pipeline", "<daily>"),
        ]
        html = qa.report.to_html(result)
        assert f"<dt>Label pipeline</dt><dd>{escape('<daily>')}</dd>" in html
        for report in (qa.report.to_text(result), html):
            assert "20261030_232054_00081_jtzu2" not in report
        saved = json.loads(qa.report.to_json(result))
        assert saved["engine_jobs"][0]["job_id"] == "20261030_232054_00081_jtzu2"

    def test_a_run_without_labels_shows_none(self) -> None:
        run = section(qa.report.to_text(run_result(check())), "Run")

        assert not any(name.startswith("Label") for name in run)


class TestMissingView:
    def test_the_data_section_says_what_counted_as_missing_once_per_column(
        self,
    ) -> None:
        missing = qa.Missing([qa.NAN], price=[qa.NAN, -999], status=["N/A"])
        result = replace(run_result(check()), missing=missing)

        data = lines(qa.report.to_text(result, width=200), "Data")

        assert data[-3:] == [
            ("Missing", "no value, or not a number"),
            ("Missing price", "no value, not a number, or -999"),
            ("Missing status", "no value, or 'N/A'"),
        ]


class TestDeliveryView:
    def test_a_delivery_not_there_is_said_once_and_the_checks_say_why(self) -> None:
        result = run_result(
            not_run(stopped_by="availability"),
            row_count=None,
            delivery=not_there(),
            source=looked_source(),
        )

        text = qa.report.to_text(result, width=200)

        assert section(text, "Summary")["Delivery"] == "FAILED"
        assert lines(text, "Delivery") == [
            ("Key", "file_date=2026-11-12"),
            ("Expected", "holdings has files where file_date is 2026-11-12"),
            ("Looked at", "2026-11-12T06:00:04+00:00"),
            ("Availability", "FAILED"),
            ("Reason", "folder_missing"),
            ("Found", "no folder /landing/holdings/file_date=2026-11-12/"),
            ("Readable", "NOT RUN"),
            ("Expected schema", "NOT RUN"),
            ("Rows", "NOT RUN"),
            ("Delivery version", DEFINITION.version[:12]),
        ]
        # Only looked at, so the data section shows no source of its own.
        assert "Source" not in section(text, "Data")
        assert "Not run: the delivery is not there (see Delivery)." in text

    def test_each_file_and_the_rows_are_one_fact_per_line(self) -> None:
        result = run_result(check(), delivery=delivered(), source=read_source())

        shown = lines(qa.report.to_text(result, width=200), "Delivery")

        assert shown[:3] == [
            ("Key", "file_date=2026-11-12"),
            ("Expected", "holdings has files where file_date is 2026-11-12"),
            ("Looked at", "2026-11-12T06:00:04+00:00"),
        ]
        assert shown[3:] == [
            ("Availability", "PASSED"),
            ("File", FILE.location),
            ("Size", "1204 bytes"),
            ("Modified at", "2026-11-12T05:41:09+00:00"),
            ("SHA-256", "b" * 64),
            ("Readable", "PASSED"),
            ("Expected schema", "PASSED"),
            ("Rows", "PASSED"),
            ("Rows held", "2000"),
            ("Rows expected", "at least 1"),
            ("Delivery version", DEFINITION.version[:12]),
        ]

    def test_a_failed_schema_lists_each_mismatch_on_its_line(self) -> None:
        mismatches = (
            SchemaMismatch(
                "column_extra", "extra column venue", "venue", observed="string"
            ),
            SchemaMismatch("column_missing", "missing column quantity", "quantity"),
        )
        failed = replace(
            delivered(),
            expected_schema=DeliveryStep(
                Status.FAILED,
                STATED["expected_schema"],
                "extra column venue; missing column quantity",
                reason="columns_mismatch",
            ),
            rows=stopped("rows", "expected_schema", "the delivery is not as expected"),
            schema_mismatches=mismatches,
        )
        result = run_result(
            not_run(stopped_by="expected_schema"), delivery=failed, source=read_source()
        )

        shown = lines(qa.report.to_text(result, width=200), "Delivery")

        start = shown.index(("Expected schema", "FAILED"))
        assert shown[start : start + 5] == [
            ("Expected schema", "FAILED"),
            ("Reason", "columns_mismatch"),
            ("Mismatch", "extra column venue"),
            ("Mismatch", "missing column quantity"),
            ("Rows", "NOT RUN"),
        ]

    def test_many_files_are_counted_after_the_first_few(self) -> None:
        many = read_source(
            *(replace(FILE, location=f"/f/{i}.parquet") for i in range(7))
        )

        page = view(run_result(check(), delivery=delivered(), source=many))

        delivery = next(s for s in page.sections if s.title == "Delivery")
        files = [f.value for f in delivery.fields if f.label == "File"]
        assert files[-1] == "and 2 more files"
        assert files[:-1] == [f"/f/{i}.parquet" for i in range(5)]

    def test_a_run_without_a_delivery_has_no_delivery_section(self) -> None:
        page = view(run_result(check()))

        assert [s.title for s in page.sections] == ["Summary", "Data"]

    def test_the_html_report_shows_the_delivery(self) -> None:
        page = qa.report.to_html(
            run_result(not_run(stopped_by="availability"), delivery=not_there())
        )

        assert "no folder /landing/holdings/file_date=2026-11-12/" in page
