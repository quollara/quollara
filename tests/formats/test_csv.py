import csv
import gzip
import io
import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import given
from hypothesis import strategies as st

from quollara.core.errors import ErrorType, SourceError
from quollara.core.parse import Declared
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
            delimiter=";",
            encoding="windows-1252",
        ).read(path)

        # Every column is text, as written; quantity is declared. NA is text:
        # what marks a missing value is the suite's missing=.
        assert result.table.to_pylist() == [
            {"name": "café", "quantity": "5"},
            {"name": "missing", "quantity": "NA"},
        ]
        assert result.declared == {
            "quantity": Declared(
                pa.int64(),
                helps="If it marks a missing value, list it for the column in "
                "the suite's missing=; otherwise fix the data.",
            )
        }
        assert result.details["encoding"] == "cp1252"
        assert result.details["delimiter"] == ";"
        assert json.loads(result.details["schema"]) == {"quantity": "int64"}

    def test_configuration_copies_mutable_inputs_and_cannot_be_changed(
        self,
        tmp_path: Path,
    ) -> None:
        schema: dict[str, pa.DataType] = {"quantity": pa.int64()}
        reader = Csv(schema=schema)
        schema["quantity"] = pa.string()
        path = tmp_path / "payload"
        path.write_text("quantity\n5\n\n")

        read = reader.read(path)
        assert read.table["quantity"].to_pylist() == ["5"]
        assert read.declared["quantity"].type == pa.int64()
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

    def test_every_column_is_read_as_written(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        path.write_text("id,quantity,price\n001,unknown,1.50\n002,7,\n")

        result = Csv(schema={"quantity": pa.int64(), "price": pa.float64()}).read(path)

        assert result.table.schema == pa.schema(
            {"id": pa.string(), "quantity": pa.string(), "price": pa.string()}
        )
        assert result.table.to_pylist() == [
            {"id": "001", "quantity": "unknown", "price": "1.50"},
            {"id": "002", "quantity": "7", "price": None},
        ]
        assert {name: d.type for name, d in result.declared.items()} == {
            "quantity": pa.int64(),
            "price": pa.float64(),
        }

    @pytest.mark.parametrize(
        "kind", [pa.string(), pa.large_string()], ids=["string", "large_string"]
    )
    def test_a_text_type_is_read_as_declared_and_not_parsed(
        self, tmp_path: Path, kind: pa.DataType
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("code\n007\n")

        result = Csv(schema={"code": kind}).read(path)

        assert result.table.schema == pa.schema({"code": kind})
        assert result.declared == {}

    @pytest.mark.parametrize(
        "kind",
        [pa.list_(pa.int64()), pa.struct([("a", pa.int64())]), pa.binary()],
        ids=["list", "struct", "binary"],
    )
    def test_a_type_no_text_can_be_read_as_is_refused(self, kind: pa.DataType) -> None:
        with pytest.raises(TypeError, match="which a CSV value cannot be read as"):
            Csv(schema={"x": kind})

    def test_a_declared_column_the_file_lacks_types_nothing(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "payload"
        path.write_text("id\n001\n")

        result = Csv(schema={"quantity": pa.int64(), "id": pa.int64()}).read(path)

        assert result.table.column_names == ["id"]
        assert list(result.declared) == ["id"]

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            ('id,s\n1,a\n2,"b\n3,c\n', "starts in row 3 is never closed"),
            ('id,s\n1,a\n2,"b', "starts in row 3 is never closed"),
            ('id,s\n1,"a"b\n2,c\n', "starts in row 2 has text after its closing quote"),
            # The open quote runs to a later field's quote; the rest is text.
            (
                'id,s\n1,"a\n2,"b"\n3,c\n',
                "starts in row 2 has text after its closing quote",
            ),
            # As above, with a comma the open field takes in: a width error
            # in pyarrow, but the quote is why.
            (
                'id,s\n1,"a\n2,"b,c"\n',
                "starts in row 2 has text after its closing quote",
            ),
            ('id,s\n1,"a""\n', "starts in row 2 is never closed"),
            ('"id,s\n1,a\n', "starts in row 1 is never closed"),
        ],
        ids=[
            "never closed",
            "cut inside the last field",
            "text after the closing quote",
            "an open quote meets a later one",
            "an open quote changes the width",
            "a doubled quote does not close",
            "in the header",
        ],
    )
    def test_a_quoted_field_that_does_not_end_as_a_field_fails_the_read(
        self, tmp_path: Path, raw: str, message: str
    ) -> None:
        path = tmp_path / "payload"
        path.write_text(raw, newline="")

        with pytest.raises(SourceError) as raised:
            Csv().read(path)

        assert str(raised.value) == (
            f"could not read the CSV: the quoted field that {message}"
        )
        assert raised.value.error_type is ErrorType.INVALID_DATA
        assert raised.value.reason == "data_invalid"
        row = int(message.split()[3])
        assert raised.value.details == {"first_row": row}

    @pytest.mark.parametrize(
        ("raw", "values"),
        [
            ('id,s\n1,"two\nlines"\n', ["two\nlines"]),
            ('id,s\n1,"say ""hi"""\n', ['say "hi"']),
            ('id,s\n1,12" pipe\n2,a"b"\n', ['12" pipe', 'a"b"']),
            ('id,s\r\n1,"a"\r\n2,b\r\n', ["a", "b"]),
            ('id,s\r1,"a\rb"\r2,c\r', ["a\rb", "c"]),
            ('id,s\n1,""\n2,"a"', [None, "a"]),
        ],
        ids=[
            "a quoted newline",
            "doubled quotes",
            "a quote inside an unquoted field",
            "CRLF line endings",
            "CR line endings",
            "an empty quoted field and no final line ending",
        ],
    )
    def test_well_quoted_fields_are_read(
        self, tmp_path: Path, raw: str, values: list[str | None]
    ) -> None:
        path = tmp_path / "payload"
        path.write_text(raw, newline="")

        assert Csv().read(path).table.column("s").to_pylist() == values

    @pytest.mark.parametrize(
        ("delimiter", "encoding"),
        [(";", "utf-8"), ("\t", "utf-16"), ("|", "shift_jis")],
    )
    def test_quotes_are_judged_in_the_files_delimiter_and_encoding(
        self, tmp_path: Path, delimiter: str, encoding: str
    ) -> None:
        good, bad = tmp_path / "good", tmp_path / "bad"
        good.write_bytes(
            f'id{delimiter}s\n1{delimiter}"ソ{delimiter}x"\n'.encode(encoding)
        )
        bad.write_bytes(f'id{delimiter}s\n1{delimiter}"ソ"x\n'.encode(encoding))
        reader = Csv(delimiter=delimiter, encoding=encoding)

        assert reader.read(good).table.column("s").to_pylist() == [f"ソ{delimiter}x"]
        with pytest.raises(SourceError, match="has text after its closing quote"):
            reader.read(bad)

    def test_a_quote_as_the_delimiter_is_only_a_delimiter(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        path.write_text('id"s\n1"a\n')

        assert Csv(delimiter='"').read(path).table.to_pylist() == [
            {"id": "1", "s": "a"}
        ]

    @pytest.mark.parametrize("shift", [-1, 0, 1], ids=lambda s: f"{s:+d}")
    @pytest.mark.parametrize("at", ["a quoted CRLF", "a row's CRLF"])
    def test_quotes_are_judged_across_a_large_file(
        self, tmp_path: Path, at: str, shift: int
    ) -> None:
        # The first 4 MiB are scanned before the rest; the boundary between
        # them falls at, or next to, a CRLF in a quoted field or ending a row.
        head = "id,s\r\n"
        rows = "".join(f"{i:07d},plain\r\n" for i in range(2**22 // 15 - 10))
        before = 4 if at == "a quoted CRLF" else -2  # from the quoted row
        filler = "x" * (2**22 + shift - before - len(head) - len(rows) - 10)
        start = f"{head}{rows}9999999,{filler}\r\n"
        assert len(start) + before == 2**22 + shift
        good, bad = tmp_path / "good", tmp_path / "bad"
        good.write_bytes(f'{start}1,"a\r\nb"\r\n2,c\r\n'.encode())
        bad.write_bytes(f'{start}1,"a\r\nb\r\n2,c\r\n'.encode())
        # The header, the plain rows and the filler's row come before it.
        quoted_row = 1 + len(rows) // 15 + 1 + 1

        assert Csv().read(good).table.num_rows == quoted_row
        with pytest.raises(SourceError) as raised:
            Csv().read(bad)

        assert raised.value.details == {"first_row": quoted_row}

    @given(
        st.text(alphabet=["a", ",", '"', "\n", "\r"], max_size=40).map(
            lambda body: f"h1,h2\n{body}"
        )
    )
    def test_refuses_quoting_exactly_when_a_strict_reader_does(self, raw: str) -> None:
        # Python's strict reader is an independent judge of the same rule.
        try:
            list(csv.reader(io.StringIO(raw, newline=""), strict=True))
            refused = False
        except csv.Error:
            refused = True
        path = _payload(raw)

        try:
            Csv().read(path)
            quoting = False
        except SourceError as error:
            quoting = "quoted field" in str(error)
        finally:
            path.unlink()

        assert quoting == refused


def _payload(text: str) -> Path:
    """Writes text to a new file of its own, as hypothesis gives no tmp_path."""
    import tempfile

    handle, name = tempfile.mkstemp(suffix=".csv")
    with open(handle, "w", newline="", encoding="utf-8") as file:
        file.write(text)
    return Path(name)
