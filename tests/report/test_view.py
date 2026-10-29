import json
import re
from dataclasses import replace
from html import escape

import pytest
from support.text_report import section

import quollara as qa
from quollara.core.errors import ErrorType
from quollara.core.result import Requirement, SnapshotInfo, Status, Step

from .html_tree import parse
from .results import (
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
        assert recorded["observed"] == 0.1
        assert recorded["required"]["minimum"] is None
        assert recorded["required"]["maximum"] == maximum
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
        assert document["checks"][0]["observed"] == 61800666026.48999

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
        assert document["error"]["message"] == REASON
        assert document["status"] == "error"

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
            snapshot=SnapshotInfo(
                source="requests.zip",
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
        assert json.loads(qa.report.to_json(result))["snapshot"]["details"] == {
            "member": "<requests>.csv",
            "encoding": "cp1252",
        }

    def test_the_rows_a_suite_checked_follow_the_dataset_in_every_format(
        self,
    ) -> None:
        result = replace(run_result(check()), where="status is '<paid>'")

        data = section(qa.report.to_text(result), "Data")
        assert list(data.items())[:2] == [
            ("Dataset", "orders"),
            ("Rows", "where status is '<paid>'"),
        ]
        rows = escape("where status is '<paid>'")
        html = qa.report.to_html(result)
        assert f"<dt>Dataset</dt><dd>orders</dd><dt>Rows</dt><dd>{rows}</dd>" in html
        assert json.loads(qa.report.to_json(result))["where"] == "status is '<paid>'"
