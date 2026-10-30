import gzip
import json
import logging
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from quollara.core.errors import ErrorType, SourceError
from quollara.formats import Csv


class TestCsv:
    def test_defaults_preserve_text_and_report_interpretation(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text('code,quantity,note\n0012,5,NA\n0013,,""\n')

        result = Csv().read(path)

        assert result.table.to_pylist() == [
            {"code": "0012", "quantity": "5", "note": "NA"},
            {"code": "0013", "quantity": None, "note": None},
        ]
        assert result.table.num_rows == 2
        assert result.details == {
            "format": "csv",
            "encoding": "utf-8",
            "delimiter": ",",
        }

    def test_declared_types_nulls_encoding_and_delimiter_are_applied(
        self,
        tmp_path: Path,
    ) -> None:
        path = tmp_path / "payload"
        path.write_bytes(b"name;quantity\ncaf\xe9;5\nmissing;NA\n")

        result = Csv(
            schema={"quantity": pa.int64()},
            null_values=["NA"],
            delimiter=";",
            encoding="windows-1252",
        ).read(path)

        assert result.table.to_pylist() == [
            {"name": "café", "quantity": 5},
            {"name": "missing", "quantity": None},
        ]
        assert result.table.num_rows == 2
        assert result.details["encoding"] == "cp1252"
        assert result.details["delimiter"] == ";"
        assert json.loads(result.details["schema"]) == {"quantity": "int64"}
        assert json.loads(result.details["null_values"]) == ["NA"]

    def test_configuration_copies_mutable_inputs_and_cannot_be_changed(
        self,
        tmp_path: Path,
    ) -> None:
        schema: dict[str, pa.DataType] = {"quantity": pa.int64()}
        null_values = ["NA"]
        reader = Csv(schema=schema, null_values=null_values)
        schema["quantity"] = pa.string()
        null_values.append("5")
        path = tmp_path / "payload"
        path.write_text("quantity\n5\nNA\n")

        assert reader.read(path).table["quantity"].to_pylist() == [5, None]
        assert reader.null_values == ("NA",)
        with pytest.raises(TypeError):
            reader.schema["quantity"] = pa.string()  # type: ignore[index]
        with pytest.raises(FrozenInstanceError):
            reader.encoding = "cp1252"  # type: ignore[misc]

    @pytest.mark.parametrize(
        ("options", "exception", "message"),
        [
            ({"delimiter": ""}, ValueError, "single character"),
            ({"delimiter": ";;"}, ValueError, "single character"),
            ({"encoding": "missing-codec"}, ValueError, "text encoding"),
            ({"encoding": "base64_codec"}, ValueError, "text encoding"),
            ({"null_values": "NA"}, TypeError, "sequence of strings"),
            ({"null_values": [None]}, TypeError, "contain strings"),
            ({"schema": {"quantity": int}}, TypeError, "not a pyarrow"),
            ({"schema": {1: pa.int64()}}, TypeError, "names must be strings"),
        ],
    )
    def test_invalid_options_are_rejected_before_reading(
        self, options: dict[str, Any], exception: type[Exception], message: str
    ) -> None:
        with pytest.raises(exception, match=message):
            Csv(**options)

    @pytest.mark.parametrize("delimiter", ["\x00", "\r", "\n", "é", "💥"])
    def test_unsupported_delimiters_are_rejected(self, delimiter: str) -> None:
        with pytest.raises(
            ValueError, match="ASCII character other than NUL, CR, or LF"
        ):
            Csv(delimiter=delimiter)

    @pytest.mark.parametrize(
        "delimiter", [",", ";", "\t", '"', "\\", " ", "\x01", "\x7f"]
    )
    def test_supported_delimiters_parse_columns(
        self, tmp_path: Path, delimiter: str
    ) -> None:
        path = tmp_path / "payload"
        path.write_text(f"id{delimiter}value\n1{delimiter}text\n")

        result = Csv(delimiter=delimiter).read(path)

        assert result.table.num_rows == 1
        assert result.table.to_pylist() == [{"id": "1", "value": "text"}]

    @pytest.mark.parametrize(
        ("raw", "width"),
        [("id,note\n1,extra,field\n", 3), ("id,note\n1\n", 1)],
        ids=["too many", "too few"],
    )
    def test_wrong_width_records_fail_the_complete_read(
        self, tmp_path: Path, raw: str, width: int
    ) -> None:
        path = tmp_path / "payload"
        path.write_text(raw)

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        assert str(raised.value) == (
            "could not read the CSV: 1 row does not have the header's 2 fields: "
            f"row 2 has {width} (the header is row 1)"
        )
        assert raised.value.error_type == ErrorType.INVALID_DATA

    def test_a_wrong_width_error_counts_every_such_row_and_quotes_none(
        self, tmp_path: Path
    ) -> None:
        # Past the first block of rows, which is read before any other.
        good = "".join(f"{i},a@example.com\n" for i in range(200_000))
        bad = "".join(f"{i},b@example.com,gift wrap\n" for i in range(5))
        path = tmp_path / "payload"
        path.write_text(f"id,email\n{good}{bad}")

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        assert str(raised.value) == (
            "could not read the CSV: 5 rows do not have the header's 2 fields: "
            "row 200002 has 3, row 200003 has 3, row 200004 has 3, and 2 more "
            "(the header is row 1)"
        )

    def test_a_quoted_newline_stays_in_its_row_when_rows_are_numbered(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text('id,note\n1,"two\nlines"\n2,ok,extra\n')

        with pytest.raises(SourceError, match="row 3 has 3"):
            Csv().read(path)

    def test_a_wrong_width_error_counts_without_rows_it_cannot_read_again(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_bytes(b"id,note\n1,a,b\n2,\xff\n")

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        assert str(raised.value) == (
            "could not read the CSV: a row does not have the header's 2 fields; "
            "it has 3"
        )
        assert raised.value.error_type == ErrorType.INVALID_DATA

    def test_blank_lines_and_quoted_newlines_do_not_add_data_records(
        self,
        tmp_path: Path,
    ) -> None:
        path = tmp_path / "payload"
        path.write_text('id,note\n1,"two\nlines"\n\n2,ok\n')

        result = Csv().read(path)

        assert result.table.num_rows == 2
        assert result.table.to_pylist() == [
            {"id": "1", "note": "two\nlines"},
            {"id": "2", "note": "ok"},
        ]

    def test_header_only_has_no_data_records(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        path.write_text("id,note\n")

        result = Csv().read(path)

        assert result.table.num_rows == 0
        assert result.table.column_names == ["id", "note"]
        assert result.table.num_rows == 0

    def test_decoding_errors_fail_the_complete_read(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        path.write_bytes(b"id,note\n1,ok\n2,caf\xe9\n")

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        # Arrow's message says "invalid UTF8" for column #1; the value stays out.
        assert str(raised.value) == "column 'note' is not valid utf-8"
        assert raised.value.error_type == ErrorType.INVALID_DATA

    def test_a_failure_it_does_not_recognize_is_named_by_its_class(
        self, tmp_path: Path
    ) -> None:
        # Arrow refuses a field longer than the block it reads at a time.
        path = tmp_path / "payload"
        path.write_text(f'id\n"{"a" * 2**21}"\n')

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        assert str(raised.value) == "could not read the CSV (ArrowInvalid)"
        assert raised.value.error_type is None

    def test_reader_does_not_implicitly_decompress(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        path.write_bytes(gzip.compress(b"id\n1\n"))

        with pytest.raises(SourceError, match="gzip-compressed") as raised:
            Csv().read(path)

        assert raised.value.error_type == ErrorType.NOT_SUPPORTED

    def test_a_column_a_value_does_not_fit_is_read_as_text(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("id,quantity,price\n001,unknown,1.50\n002,7,\n")

        result = Csv(schema={"quantity": pa.int64(), "price": pa.float64()}).read(path)

        assert result.unreadable_columns == {
            "quantity": "a value is not a valid int64, so the column was read as "
            "text; if it marks a missing value, list it in null_values="
        }
        types: dict[str, pa.DataType] = {
            "id": pa.string(),
            "quantity": pa.string(),
            "price": pa.float64(),
        }
        assert result.table.schema == pa.schema(types)
        assert result.table.column("quantity").to_pylist() == ["unknown", "7"]
        assert result.table.column("price").to_pylist() == [1.5, None]

    def test_every_column_a_value_does_not_fit_is_read_as_text(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("a,b,c\nx,1,y\n")
        schema: dict[str, pa.DataType] = {
            "a": pa.int64(),
            "b": pa.int64(),
            "c": pa.date32(),
        }

        result = Csv(schema=schema).read(path)

        assert result.unreadable_columns.keys() == {"a", "c"}
        assert "not a valid date32[day]" in result.unreadable_columns["c"]
        assert result.table.column("b").type == pa.int64()

    def test_the_reason_never_quotes_the_value_and_the_log_does(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("account,amount\nACC-7731,1\n")

        with caplog.at_level(logging.WARNING, logger="quollara"):
            result = Csv(schema={"account": pa.int64()}).read(path)

        assert "ACC-7731" not in result.unreadable_columns["account"]
        [record] = caplog.records
        assert record.name == "quollara.formats.csv"
        assert "'account'" in record.getMessage()
        assert record.exc_info is not None
        assert "ACC-7731" in str(record.exc_info[1])

    @pytest.mark.parametrize("blank", [" ", "  ", "\t"])
    def test_a_field_of_only_spaces_is_not_called_empty(
        self, tmp_path: Path, blank: str
    ) -> None:
        path = tmp_path / "payload"
        path.write_text(f"label,number\na,{blank}\n")

        result = Csv(schema={"number": pa.float64()}).read(path)

        assert result.unreadable_columns == {
            "number": "a field of only spaces or tabs is not a valid double, so "
            "the column was read as text; only an empty field is a missing "
            "value, unless null_values= lists it"
        }

    def test_missing_declared_column_is_not_silently_ignored(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("id\n001\n")

        with pytest.raises(SourceError, match="schema names column 'quantity'"):
            Csv(schema={"quantity": pa.int64()}).read(path)
