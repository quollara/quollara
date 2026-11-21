"""What a run records about a table it read, the same on every engine."""

from __future__ import annotations

from quollara.core.result import RunResult, SourceKind


def table_columns(result: RunResult) -> list[tuple[str, str]]:
    """Returns the columns a run read from a table, as its record lists them.

    Also checks what every table's record holds: a source that was read, of
    kind table, with its columns numbered from 1 and no files.
    """
    assert result.source is not None
    assert result.source.read
    assert result.source.kind is SourceKind.TABLE
    record = result.to_dict()
    assert record["source_files"] == []
    assert record["run"]["source_name"] == result.source.name
    rows = record["source_columns"]
    assert [row["ordinal_position"] for row in rows] == list(range(1, len(rows) + 1))
    return [(row["column_name"], row["data_type"]) for row in rows]
