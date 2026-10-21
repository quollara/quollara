import json

import quollara as qa
from quollara.core.result import SnapshotInfo

from .results import STARTED, check, run_result


def test_snapshot_details_are_shown_in_every_format_and_escaped_in_html() -> None:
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
