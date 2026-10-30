"""The JSON report: a run result as a versioned, strictly valid JSON document."""

from __future__ import annotations

import json

from quollara.core.record import RecordInput, read


def to_json(result: RecordInput, *, indent: int | None = 2) -> str:
    """Returns a run result as a JSON document.

    A live result or saved document is validated against the published
    contract. Observed and required values are exact text with type fields;
    counts remain integers. Text outside ASCII is kept as is.

    Example::

        report = qa.report.to_json(result)
        pathlib.Path("report.json").write_text(report, encoding="utf-8")

    Args:
        result: A live result or decoded run-record document.
        indent: Spaces per indentation level, or None for a single line.

    Returns:
        The JSON document.

    Raises:
        ValueError: If the record is malformed or uses an unsupported version.
    """
    return json.dumps(
        read(result).to_dict(), indent=indent, ensure_ascii=False, allow_nan=False
    )
