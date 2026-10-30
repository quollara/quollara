import pickle
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

import quollara as qa
from quollara.core.errors import ErrorType
from quollara.core.format import ReadResult
from quollara.sources._reading import ReadingError


class WholeText:
    def read(self, path: Path) -> ReadResult:
        return ReadResult(
            pa.table({"text": [path.read_text()]}), {"format": "whole_text"}
        )


class TestReading:
    @pytest.mark.parametrize(
        "options",
        [
            {"schema": {}},
            {"null_values": []},
            {"encoding": "utf-8"},
            {"delimiter": ","},
        ],
    )
    def test_explicit_reader_never_silently_ignores_source_keywords(
        self,
        options: dict[str, Any],
    ) -> None:
        with pytest.raises(ValueError, match=r"put.*on the format reader"):
            qa.sources.File("absent.csv", format=qa.formats.Csv(), **options)

    @pytest.mark.parametrize("invalid", [object(), qa.formats.Csv, 42])
    def test_file_requires_a_reader_instance_or_format_name(self, invalid: Any) -> None:
        with pytest.raises(TypeError, match="format reader"):
            qa.sources.File("absent.csv", format=invalid)

    def test_custom_reader_uses_verified_payload_and_retains_interpretation(
        self,
        tmp_path: Path,
    ) -> None:
        path = tmp_path / "input.unknown"
        path.write_text("every byte is part of one value\n")

        snapshot = qa.sources.File(path, format=WholeText()).snapshot()

        assert snapshot.table.to_pylist() == [
            {"text": "every byte is part of one value\n"}
        ]
        assert snapshot.info.details == {"format": "whole_text"}
        assert snapshot.info.fingerprint is not None

    def test_formats_are_not_additional_source_types(self) -> None:
        assert not hasattr(qa.formats.Csv(), "snapshot")
        assert not hasattr(qa.formats.Parquet(), "snapshot")


class TestReadingError:
    def test_its_message_says_the_reason_then_what_helps(self) -> None:
        error = ReadingError(
            "'a.csv.gz' uses unsupported compression",
            ErrorType.NOT_SUPPORTED,
            helps="Decompress it first.",
        )

        assert isinstance(error, ValueError)
        assert str(error) == (
            "'a.csv.gz' uses unsupported compression; decompress it first"
        )

    def test_a_run_records_its_type_and_advice_apart_from_the_reason(self) -> None:
        error = ReadingError(
            "cannot tell the format of 'data' from its extension",
            ErrorType.INVALID_DEFINITION,
            helps="Pass format='csv' or format='parquet'.",
        )

        recorded = error.source_error("resource 'abc'")

        assert str(recorded) == (
            "resource 'abc': cannot tell the format of 'data' from its extension"
        )
        assert (recorded.error_type, recorded.helps) == (
            ErrorType.INVALID_DEFINITION,
            "Pass format='csv' or format='parquet'.",
        )

    def test_can_be_pickled(self) -> None:
        error = ReadingError("unknown format 'xlsx'", ErrorType.NOT_SUPPORTED)

        copy = pickle.loads(pickle.dumps(error))

        assert (str(copy), copy.error_type, copy.helps) == (
            "unknown format 'xlsx'",
            ErrorType.NOT_SUPPORTED,
            None,
        )
