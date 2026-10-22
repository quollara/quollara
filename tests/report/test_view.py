import json
from html import escape
from typing import Any

import pytest

import quollara as qa
from quollara.core.result import FailingRowsResult, SnapshotInfo

from .results import STARTED, check, run_result

REASON = "could not write <orders> & requests"


class TestView:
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
