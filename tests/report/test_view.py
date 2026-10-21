import json
from dataclasses import replace
from html import escape

import pytest

import quollara as qa
from quollara.core.result import SnapshotInfo

from .results import STARTED, check, run_result


class TestView:
    @pytest.mark.parametrize("field", ["execution_error", "export_error"])
    def test_run_errors_are_shown_even_with_no_checks(self, field: str) -> None:
        reason = "could not write <orders> & requests"
        result = replace(
            run_result(),
            execution_error=reason if field == "execution_error" else None,
            export_error=reason if field == "export_error" else None,
        )

        assert reason in qa.report.to_text(result, width=1000)
        assert escape(reason) in qa.report.to_html(result)
        document = json.loads(qa.report.to_json(result))
        assert document[field] == reason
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
