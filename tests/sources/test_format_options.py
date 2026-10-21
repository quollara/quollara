from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

import quollara as qa
from quollara.core.format import ReadResult


@pytest.mark.parametrize(
    "options",
    [{"schema": {}}, {"null_values": []}, {"encoding": "utf-8"}, {"delimiter": ","}],
)
def test_explicit_reader_never_silently_ignores_source_keywords(
    options: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match=r"put.*on the format reader"):
        qa.sources.File("absent.csv", format=qa.formats.Csv(), **options)


@pytest.mark.parametrize("invalid", [object(), qa.formats.Csv, 42])
def test_file_requires_a_reader_instance_or_format_name(invalid: Any) -> None:
    with pytest.raises(TypeError, match="format reader"):
        qa.sources.File("absent.csv", format=invalid)


class WholeText:
    def read(self, path: Path) -> ReadResult:
        return ReadResult(
            pa.table({"text": [path.read_text()]}), 1, {"format": "whole_text"}
        )


def test_custom_reader_uses_verified_payload_and_retains_interpretation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "input.unknown"
    path.write_text("every byte is part of one value\n")

    snapshot = qa.sources.File(path, format=WholeText()).snapshot()

    assert snapshot.table.to_pylist() == [{"text": "every byte is part of one value\n"}]
    assert snapshot.info.details == {"format": "whole_text"}
    assert snapshot.info.sha256 is not None


def test_formats_are_not_additional_source_types() -> None:
    assert not hasattr(qa.sources, "CsvRecords")
    assert not hasattr(qa.formats.Csv(), "snapshot")
    assert not hasattr(qa.formats.Parquet(), "snapshot")
