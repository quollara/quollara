"""The JSON report: a run result as a versioned, strictly valid JSON document."""

from __future__ import annotations

import json

from quollara.core.record import RecordInput, as_result


def to_json(result: RecordInput, *, indent: int | None = 2) -> str:
    """Returns a run result as a JSON document.

    The document is ``result.to_dict()``; a saved document is validated
    first and written back the same. Observed and required values are exact
    text with type fields; counts remain integers. Text outside ASCII is
    kept as is.

    Example:
        ```python
        report = qa.report.to_json(result)
        pathlib.Path("report.json").write_text(report, encoding="utf-8")
        ```

    Args:
        result: A live result or decoded run-record document.
        indent: Spaces per indentation level, or None for a single line.

    Returns:
        The JSON document.

    Raises:
        ValueError: If a saved document is malformed or of another version.
    """
    return json.dumps(
        as_result(result).to_dict(), indent=indent, ensure_ascii=False, allow_nan=False
    )
