import json
from dataclasses import replace
from html import escape
from typing import Any

import pytest
from support.text_report import section

import quollara as qa
from quollara.core.result import FailingRowsResult, Requirement, SnapshotInfo, Status

from .html_tree import parse
from .results import STARTED, check, run_result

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
                failing_count=None,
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
                failing_count=None,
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
        checked = replace(
            checked,
            status=status,
            error="could not compute" if status is Status.ERROR else None,
        )
        result = run_result(
            checked, runtime_error="could not run" if status is Status.NOT_RUN else None
        )

        assert "rounding" not in qa.report.to_text(result, width=1000)
        assert "rounding" not in qa.report.to_html(result)

    @pytest.mark.parametrize(
        ("errors", "recorded"),
        [
            ({"read_error": REASON}, ("read_error",)),
            ({"runtime_error": REASON}, ("runtime_error",)),
            (
                {"failing_rows": FailingRowsResult("memory", error=REASON)},
                ("failing_rows", "error"),
            ),
        ],
        ids=["read", "runtime", "failing rows"],
    )
    def test_run_errors_are_shown_even_with_no_checks(
        self, errors: dict[str, Any], recorded: tuple[str, ...]
    ) -> None:
        result = run_result(**errors)

        assert qa.report.to_text(result, width=1000).count(REASON) == 1
        assert qa.report.to_html(result).count(escape(REASON)) == 1
        document = json.loads(qa.report.to_json(result))
        value: Any = document
        for key in recorded:
            value = value[key]
        assert value == REASON
        assert document["status"] == "error"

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
