"""The JSON report: a run result as a versioned, strictly valid JSON document."""

from __future__ import annotations

import json

from quollara.core.result import RunResult


def to_json(result: RunResult, *, indent: int | None = 2) -> str:
    """Returns a run result as a JSON document.

    The document is ``result.to_dict()``: it starts with ``schema_version``,
    and NaN and infinities are encoded as strings, so any strict JSON parser
    accepts it. Text outside ASCII is kept as is.

    Example::

        report = qa.report.to_json(result)
        pathlib.Path("report.json").write_text(report, encoding="utf-8")

    Args:
        result: The run result to report.
        indent: Spaces per indentation level, or None for a single line.

    Returns:
        The JSON document.
    """
    return json.dumps(
        result.to_dict(), indent=indent, ensure_ascii=False, allow_nan=False
    )
