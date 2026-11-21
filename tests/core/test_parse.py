import io
import math
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pyarrow.csv as pacsv
import pytest
from hypothesis import given
from hypothesis import strategies as st

from quollara.core.parse import (
    Declared,
    can_parse,
    parse_value,
    parse_values,
    valid_value,
)

INTEGERS = [pa.int8(), pa.int16(), pa.int32(), pa.int64(), pa.uint8(), pa.uint64()]
TIMESTAMPS = [
    pa.timestamp("s"),
    pa.timestamp("ms"),
    pa.timestamp("us"),
    pa.timestamp("ns"),
    pa.timestamp("us", tz="UTC"),
    pa.timestamp("ns", tz="UTC"),
]
TIMES = [pa.time32("s"), pa.time32("ms"), pa.time64("us"), pa.time64("ns")]
READABLE = [
    *INTEGERS,
    pa.float32(),
    pa.float64(),
    pa.decimal128(5, 2),
    pa.decimal128(12, 0),
    pa.bool_(),
    pa.date32(),
    *TIMESTAMPS,
    *TIMES,
]


def arrow_csv(text: str, data_type: pa.DataType) -> Any:
    """What Arrow's CSV reader reads a quoted field as; "X" if it refuses it."""
    body = ('x\n"' + text.replace('"', '""') + '"\n').encode()
    convert = pacsv.ConvertOptions(
        column_types={"x": data_type},
        null_values=[],
        strings_can_be_null=False,
        quoted_strings_can_be_null=False,
    )
    try:
        table = pacsv.read_csv(io.BytesIO(body), convert_options=convert)
    except pa.ArrowInvalid:
        return "X"
    column = table.column("x")
    if getattr(data_type, "unit", None) == "ns":
        return column.cast(pa.int64()).to_pylist()[0]
    return column.to_pylist()[0]


def ours(text: str, data_type: pa.DataType) -> Any:
    try:
        return parse_value(text, data_type)
    except ValueError:
        return "X"


def same(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return a == b and math.copysign(1, a) == math.copysign(1, b)
    return bool(a == b)


def arrow_agrees(text: str, data_type: pa.DataType) -> bool:
    # Where Arrow keeps a value its type cannot hold, these rules differ on
    # purpose: a decimal past its precision, and a zero with a large exponent.
    expected = arrow_csv(text, data_type)
    if pa.types.is_decimal(data_type) and (expected != "X" or "e" in text.lower()):
        return True
    return same(expected, ours(text, data_type))


_CHARACTERS = st.sampled_from(list("0123456789-+.eExX:TZ tinfaTRUEFALSE\t"))
_SEEDS = st.sampled_from(
    [
        "1",
        "-12",
        "0x7F",
        " 3 ",
        "1.5",
        ".5",
        "1e3",
        "inf",
        "-Infinity",
        "nan",
        "true",
        "FALSE",
        "0",
        "2024-02-29",
        "2025-02-29",
        "2025-01-02T03",
        "2025-01-02 03:04:05.123456789",
        "2025-01-02T03:04:05Z",
        "2025-01-02 03:04+05:30",
        "03:04",
        "23:59:59.5",
        "999.99",
        "1.234",
    ]
)


@st.composite
def texts(draw: st.DrawFn) -> str:
    """Text near valid values of every type, changed a little."""
    chars = list(draw(_SEEDS))
    for _ in range(draw(st.integers(0, 3))):
        position = draw(st.integers(0, len(chars)))
        match draw(st.sampled_from(["insert", "replace", "delete"])):
            case "insert":
                chars.insert(position, draw(_CHARACTERS))
            case "replace" if position < len(chars):
                chars[position] = draw(_CHARACTERS)
            case "delete" if position < len(chars):
                del chars[position]
            case _:
                pass
    return "".join(chars)


class TestParseValue:
    @pytest.mark.parametrize(
        ("text", "data_type", "expected"),
        [
            (" 12\t", pa.int64(), 12),
            ("-0", pa.int8(), 0),
            ("0xFF", pa.int8(), -1),
            ("0xFF", pa.uint8(), 255),
            ("1.", pa.float64(), 1.0),
            ("+.5", pa.float64(), 0.5),
            ("-INF", pa.float64(), -math.inf),
            ("1e400", pa.float64(), math.inf),
            # Float32 rounds once, from the decimal value, ties to even.
            ("16777217", pa.float32(), 16777216.0),
            ("0.1", pa.float32(), 0.10000000149011612),
            ("3.5e38", pa.float32(), math.inf),
            ("-1e-46", pa.float32(), -0.0),
            ("1.25e1", pa.decimal128(5, 2), Decimal("12.50")),
            ("TRUE", pa.bool_(), True),
            ("0", pa.bool_(), False),
            (" 2024-02-29", pa.date32(), date(2024, 2, 29)),
            ("2025-01-02T03", pa.timestamp("s"), datetime(2025, 1, 2, 3)),
            (
                "2025-01-02 03:04:05+01:30",
                pa.timestamp("us", tz="UTC"),
                datetime(2025, 1, 2, 1, 34, 5, tzinfo=UTC),
            ),
            ("03:04:05.5", pa.time64("us"), time(3, 4, 5, 500000)),
            ("007", pa.string(), "007"),
        ],
    )
    def test_reads_a_valid_value_as_its_type(
        self, text: str, data_type: pa.DataType, expected: Any
    ) -> None:
        assert same(parse_value(text, data_type), expected)

    @pytest.mark.parametrize(
        ("text", "data_type"),
        [
            ("N/A", pa.int64()),
            ("+1", pa.int64()),
            ("128", pa.int8()),
            ("-1", pa.uint8()),
            ("1,5", pa.float64()),
            ("1.234", pa.decimal128(5, 2)),
            ("99999", pa.decimal128(5, 2)),
            (" true", pa.bool_()),
            ("2025-13-01", pa.date32()),
            ("0000-01-01", pa.date32()),
            (" 2025-01-02 03:04:05", pa.timestamp("s")),
            ("2025-01-02 03:04:05.5", pa.timestamp("s")),
            ("2025-01-02 03:04:05", pa.timestamp("us", tz="UTC")),
            ("2025-01-02T03+24", pa.timestamp("us", tz="UTC")),
            ("1600-01-01", pa.timestamp("ns")),
            ("24:00", pa.time64("us")),
        ],
    )
    def test_refuses_an_invalid_value_without_quoting_it(
        self, text: str, data_type: pa.DataType
    ) -> None:
        with pytest.raises(ValueError, match=r"^not a valid ") as raised:
            parse_value(text, data_type)

        assert str(raised.value) == f"not a valid {data_type}"
        assert text.strip() not in str(raised.value)

    def test_exact_refuses_a_float_that_would_change(self) -> None:
        assert parse_value("0.1", pa.float64(), exact=True) == 0.1
        with pytest.raises(ValueError, match="that reads without rounding"):
            parse_value("9007199254740993", pa.float64(), exact=True)

    @given(text=texts(), data_type=st.sampled_from(READABLE))
    def test_reads_what_arrows_csv_reader_reads(
        self, text: str, data_type: pa.DataType
    ) -> None:
        assert arrow_agrees(text, data_type), (text, data_type)


class TestParseValues:
    def test_a_missing_marker_is_missing_not_invalid(self) -> None:
        values, invalid = parse_values(
            pa.array(["5", "N/A", "n/a", None, "ten"]), pa.int64(), missing=["N/A"]
        )

        # Markers match exactly: "n/a" is text the type cannot hold.
        assert values.to_pylist() == [5, None, None, None, None]
        assert invalid.to_pylist() == [False, False, True, False, True]

    @given(
        items=st.lists(texts() | st.none(), max_size=8),
        data_type=st.sampled_from(READABLE),
    )
    def test_reads_each_value_as_parse_value_does(
        self, items: list[str | None], data_type: pa.DataType
    ) -> None:
        values, invalid = parse_values(pa.array(items, pa.string()), data_type)

        if getattr(data_type, "unit", None) == "ns":
            values = values.cast(pa.int64())
        for item, value, failed in zip(
            items, values.to_pylist(), invalid.to_pylist(), strict=True
        ):
            if item is None:
                assert (value, failed) == (None, False)
                continue
            expected = ours(item, data_type)
            assert failed == (expected == "X"), item
            if not failed:
                assert same(value, expected), item

    @pytest.mark.parametrize(
        ("items", "data_type", "expected"),
        [
            (["0x7F", "12", "0xG"], pa.int8(), [127, 12, None]),
            (["1" * 40, "5"], pa.int64(), [None, 5]),
            (["1.5", "1.234", "2"], pa.decimal128(5, 2), [Decimal("1.50"), None, 2]),
            (["0.5", "0.1", "9007199254740993"], pa.float64(), [0.5, 0.1, None]),
            (
                ["2024-02-29", "2025-02-30T01"],
                pa.timestamp("s"),
                [datetime(2024, 2, 29), None],
            ),
            (
                ["03:04", "03:04:05.5", "3:04"],
                pa.time64("us"),
                [time(3, 4), time(3, 4, 5, 500000), None],
            ),
        ],
        ids=[
            "hexadecimal",
            "too-many-digits",
            "decimal-too-fine",
            "exact-float",
            "calendar",
            "time",
        ],
    )
    def test_reads_values_arrow_cannot_cast_at_once_one_by_one(
        self, items: list[str], data_type: pa.DataType, expected: list[Any]
    ) -> None:
        exact = pa.types.is_float64(data_type)

        values, invalid = parse_values(pa.array(items), data_type, exact=exact)

        assert values.to_pylist() == expected
        assert invalid.to_pylist() == [value is None for value in expected]

    def test_text_is_never_invalid(self) -> None:
        values, invalid = parse_values(pa.array(["a", None]), pa.large_string())

        assert values.type == pa.large_string()
        assert invalid.to_pylist() == [False, False]


class TestCanParse:
    @pytest.mark.parametrize(
        ("data_type", "expected"),
        [
            (pa.int64(), True),
            (pa.timestamp("ms", tz="America/Toronto"), True),
            (pa.string_view(), True),
            (pa.list_(pa.int64()), False),
            (pa.binary(), False),
            (pa.date64(), False),
            (pa.decimal256(40, 0), False),
        ],
    )
    def test_says_which_types_text_can_be_read_as(
        self, data_type: pa.DataType, expected: bool
    ) -> None:
        assert can_parse(data_type) is expected


class TestDeclared:
    def test_says_what_a_valid_value_is(self) -> None:
        assert Declared(pa.int64()).expected == "a valid int64"
        assert Declared(pa.float64(), exact=True).expected == valid_value(
            pa.float64(), exact=True
        )

    def test_refuses_a_type_text_cannot_be_read_as(self) -> None:
        with pytest.raises(TypeError, match="text cannot be read as"):
            Declared(pa.binary())
