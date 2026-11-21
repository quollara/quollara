"""How text is read as a declared type: Quollara's own rules, value by value.

A file holds text. A source that declares a column's type, such as a CSV
``schema=``, reads the column as text, and :class:`~quollara.core.ir.Parse`
applies these rules to each value. Each value is decided once, and the first
test that matches wins:

1. **missing:** the source read no value (an empty field, or one of
   a marker the suite's ``missing=`` lists for the column);
2. **valid:** the text follows the rule for the type, below;
3. **invalid:** anything else. Reading it fails on that row.

The rules accept what Arrow's CSV reader accepts for valid data, so a valid
file reads the same, with two exceptions, where Arrow's value does not fit
the declared type or cannot be held: a decimal with more digits than its
precision, and a date or timestamp in the year 0, are invalid here. A zero
written with a large exponent, such as ``0e40``, is a valid zero here.

- **Integers** (``int8`` to ``int64``, ``uint8`` to ``uint64``): decimal
  digits with an optional ``-`` (not for unsigned types), or ``0x`` and up
  to twice the type's bytes in hexadecimal digits, read as the type's bit
  pattern (``0xFF`` is -1 as ``int8``). Spaces and tabs around the value
  are ignored. The value must fit the type.
- **Floats** (``float32``, ``float64``): decimal digits with an optional
  ``+`` or ``-``, a point and an exponent, such as ``1.``, ``.5`` and
  ``-1.5e3``; or ``inf``, ``infinity`` or ``nan`` in any case, with an
  optional sign. Spaces and tabs around it are ignored. The value is the
  nearest float of the type; one too large is infinite. With ``exact``, a
  value whose float's shortest text is another number is invalid, so no
  digit changes.
- **Decimals** (``decimal128``): as floats, without the words, such as
  ``12.5`` or ``1.25e1``. The value must have no more digits after the point
  than the scale allows, once trailing zeros are dropped, and fit the
  precision. No value is rounded.
- **Booleans:** ``true``, ``True``, ``TRUE`` or ``1``; ``false``,
  ``False``, ``FALSE`` or ``0``, exactly.
- **Dates** (``date32``): ``YYYY-MM-DD``, a real calendar date from the
  year 1 to 9999. Spaces and tabs around it are ignored.
- **Timestamps** (``timestamp``): ``YYYY-MM-DD``, then optionally ``T`` or
  a space and ``hh``, ``hh:mm``, ``hh:mm:ss`` or ``hh:mm:ss.f`` with up to
  as many fraction digits as the unit holds (none for seconds, 3 for
  milliseconds, 6 for microseconds, 9 for nanoseconds). Without a time
  zone, there is no offset. With one, the time and an offset are required,
  right after it: ``Z``, ``+hh``, ``+hhmm`` or ``+hh:mm`` (or ``-``), up
  to 23 hours and 59 minutes; the value is that instant. Nothing around it
  is ignored. In nanoseconds, the value must fit Int64, from about 1677 to
  2262.
- **Times** (``time32``, ``time64``): ``hh:mm``, ``hh:mm:ss`` or
  ``hh:mm:ss.f``, with fraction digits as for timestamps. Spaces and tabs
  around it are ignored.
- **Text** (``string``, ``large_string``, ``string_view``): the text itself.

No other type can be read from text.
"""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

__all__ = ["Declared", "can_parse", "parse_value", "parse_values", "valid_value"]


@dataclass(frozen=True, slots=True)
class Declared:
    """A column read as text, and how its values are read as a type.

    Attributes:
        type: The type each value is read as, by these rules.
        exact: For a float type, whether a value the float would change is
            invalid.
        helps: What helps when a value is invalid, as a sentence, such as
            the source's advice to list a marker in the suite's ``missing=``; None
            for the general advice.
    """

    type: pa.DataType
    exact: bool = False
    helps: str | None = None

    def __post_init__(self) -> None:
        """Validates the type.

        Raises:
            TypeError: If text cannot be read as the type.
        """
        if not can_parse(self.type):
            raise TypeError(f"text cannot be read as {self.type}")

    @property
    def expected(self) -> str:
        """What a valid value is, as messages say it: ``"a valid int64"``."""
        return valid_value(self.type, exact=self.exact)


def can_parse(data_type: pa.DataType) -> bool:
    """Reports whether text can be read as a type, by these rules.

    Args:
        data_type: The declared type.

    Returns:
        True for the integer, float, decimal128, boolean, date32,
        timestamp, time and text types; False for any other.
    """
    return _rule_of(data_type) is not None


def valid_value(data_type: pa.DataType, *, exact: bool = False) -> str:
    """Says what a valid value is, as messages say it.

    Args:
        data_type: The declared type.
        exact: Whether a float that would change is invalid.

    Returns:
        Such as ``"a valid int64"``, or ``"a valid float64 that reads
        without rounding"`` with ``exact``.
    """
    if exact:
        return f"a valid {data_type} that reads without rounding"
    return f"a valid {data_type}"


def parse_value(text: str, data_type: pa.DataType, *, exact: bool = False) -> Any:
    """Reads one value as a type, by these rules.

    Args:
        text: The text.
        data_type: The declared type, for which :func:`can_parse` is true.
        exact: For a float type, whether a value the float would change is
            invalid.

    Returns:
        The value, as a plain Python value: an ``int``, ``float``,
        ``Decimal``, ``bool``, ``date``, ``datetime`` (aware, in UTC, for a
        type with a time zone; for nanoseconds, a ``datetime`` holds only
        microseconds, so the value is the ``int`` of nanoseconds since the
        epoch), ``time`` (likewise, ``int`` nanoseconds since midnight for
        ``time64[ns]``) or ``str``.

    Raises:
        ValueError: If the text is not a valid value of the type. The
            message never quotes the text.
        TypeError: If text cannot be read as the type at all.
    """
    rule = _rule_of(data_type)
    if rule is None:
        raise TypeError(f"text cannot be read as {data_type}")
    value = rule(text, data_type, exact)
    if value is _INVALID:
        raise ValueError(f"not {valid_value(data_type, exact=exact)}")
    return value


def parse_values(
    text: pa.Array[Any] | pa.ChunkedArray[Any],
    data_type: pa.DataType,
    *,
    exact: bool = False,
    missing: Sequence[str] = (),
) -> tuple[pa.Array[Any], pa.Array[Any]]:
    """Reads text values as a type, by these rules, all at once.

    It gives the values :func:`parse_value` gives, computed with Arrow's
    own conversions once the text is known to be valid.

    Args:
        text: The text, with null for a missing value.
        data_type: The declared type, for which :func:`can_parse` is true.
        exact: For a float type, whether a value the float would change is
            invalid.
        missing: Text that marks a missing value, such as ``"N/A"``, matched
            exactly: a value written so is missing, not invalid.

    Returns:
        The values, of ``data_type``, null where missing or invalid; and a
        boolean array, never null, true where a value is invalid.

    Raises:
        TypeError: If text cannot be read as the type at all.
    """
    if _rule_of(data_type) is None:
        raise TypeError(f"text cannot be read as {data_type}")
    combined = text.combine_chunks() if isinstance(text, pa.ChunkedArray) else text
    strings: Any = combined.cast(pa.large_string())
    if missing:
        marked = pc.fill_null(
            pc.is_in(strings, value_set=pa.array(list(missing), pa.large_string())),
            False,
        )
        strings = pc.if_else(marked, pa.scalar(None, pa.large_string()), strings)
    if _is_text(data_type):
        return strings.cast(data_type), pa.array([False] * len(strings), pa.bool_())
    pattern = _SHAPES[_family(data_type)](data_type)
    shaped: Any = pc.fill_null(pc.match_substring_regex(strings, pattern), False)
    present: Any = pc.is_valid(strings)
    fast = _ARRAYS.get(_family(data_type))
    read = None if fast is None else fast(_where(shaped, strings), data_type, exact)
    if read is not None:
        # Arrow decided every value at once.
        whole, fits = read
        valid = pc.and_(shaped, pc.fill_null(fits, False))
        kept = pc.if_else(valid, whole, pa.scalar(None, whole.type))
        return kept.cast(data_type), pc.and_(present, pc.invert(valid))
    candidates: list[str] = pc.filter(strings, shaped).to_pylist()
    positions: list[int] = pc.indices_nonzero(shaped).to_pylist()
    values: list[Any] = [None] * len(strings)
    convert = _VECTORS.get(_family(data_type))
    if convert is not None and candidates:
        converted = convert(candidates, data_type, exact)
    else:
        rule = _rule_of(data_type)
        assert rule is not None
        converted = [rule(item, data_type, exact) for item in candidates]
    for position, value in zip(positions, converted, strict=True):
        values[position] = value
    invalid = [
        bool(is_present) and (value is None or value is _INVALID)
        for is_present, value in zip(present.to_pylist(), values, strict=True)
    ]
    kept = [None if value is _INVALID else value for value in values]
    return _array(kept, data_type), pa.array(invalid, pa.bool_())


_INVALID: Any = object()
"""What a rule returns for text that is not a valid value."""

_SPACE = "[ \t]*"


def _family(data_type: Any) -> str:
    if pa.types.is_integer(data_type):
        return "integer"
    if pa.types.is_float32(data_type) or pa.types.is_float64(data_type):
        return "float"
    if pa.types.is_decimal128(data_type):
        return "decimal"
    if pa.types.is_boolean(data_type):
        return "boolean"
    if pa.types.is_date32(data_type):
        return "date"
    if pa.types.is_timestamp(data_type):
        return "timestamp"
    if pa.types.is_time32(data_type) or pa.types.is_time64(data_type):
        return "time"
    if _is_text(data_type):
        return "text"
    return "other"


def _is_text(data_type: Any) -> bool:
    return (
        pa.types.is_string(data_type)
        or pa.types.is_large_string(data_type)
        or pa.types.is_string_view(data_type)
    )


# Integers.


def _integer_shape(data_type: Any) -> str:
    digits = 2 * data_type.bit_width // 8
    sign = "" if pa.types.is_unsigned_integer(data_type) else "-?"
    return f"^{_SPACE}({sign}[0-9]+|0[xX][0-9a-fA-F]{{1,{digits}}}){_SPACE}$"


def _integer(text: str, data_type: Any, exact: bool) -> Any:
    if not re.fullmatch(_integer_shape(data_type), text):
        return _INVALID
    stripped = text.strip(" \t")
    bits = data_type.bit_width
    signed = pa.types.is_signed_integer(data_type)
    if stripped[:2] in ("0x", "0X"):
        value = int(stripped[2:], 16)
        # The digits are the type's bit pattern.
        if signed and value >= 2 ** (bits - 1):
            value -= 2**bits
        return value
    value = int(stripped)
    low, high = (
        (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1) if signed else (0, 2**bits - 1)
    )
    return value if low <= value <= high else _INVALID


# Floats and decimals.

_NUMBER = r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?"
_WORD = r"[+-]?([iI][nN][fF]([iI][nN][iI][tT][yY])?|[nN][aA][nN])"


def _float_shape(data_type: Any) -> str:
    return f"^{_SPACE}({_NUMBER}|{_WORD}){_SPACE}$"


def _decimal_shape(data_type: Any) -> str:
    return f"^{_SPACE}{_NUMBER}{_SPACE}$"


def _float(text: str, data_type: Any, exact: bool) -> Any:
    if not re.fullmatch(_float_shape(data_type), text):
        return _INVALID
    stripped = text.strip(" \t")
    word = stripped.lstrip("+-").lower()
    if word in ("inf", "infinity"):
        return -math.inf if stripped.startswith("-") else math.inf
    if word == "nan":
        return math.nan
    exact_value = Fraction(Decimal(stripped))
    if pa.types.is_float32(data_type):
        value = _nearest_float32(exact_value)
    else:
        value = _nearest_float64(exact_value)
    # Exact: the float's shortest text, which Arrow writes, must be the same
    # number as the text, so that no digit changes.
    if exact and (
        not math.isfinite(value) or Decimal(repr(value)) != Decimal(stripped)
    ):
        return _INVALID
    # A negative value that rounds to zero keeps its sign.
    if value == 0 and stripped.startswith("-"):
        return -0.0
    return value


def _nearest_float64(value: Fraction) -> float:
    try:
        return float(value)  # correctly rounded, ties to even
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _nearest_float32(value: Fraction) -> float:
    """The float32 nearest an exact value, ties to even, as a Python float."""
    if value == 0:
        return 0.0
    largest = Fraction(struct.unpack("f", b"\xff\xff\x7f\x7f")[0])
    # Beyond half a step past the largest float32, the value is infinite.
    if abs(value) >= largest + Fraction(2**103, 1):
        return math.inf if value > 0 else -math.inf
    near = struct.unpack("f", struct.pack("f", _nearest_float64(value)))[0]
    # Rounding to float64 first can round twice; compare the neighbours.
    candidates = {near, _step32(near, 1), _step32(near, -1)}
    finite = [c for c in candidates if math.isfinite(c)]

    def distance(candidate: float) -> tuple[Fraction, int]:
        bits = struct.unpack("I", struct.pack("f", candidate))[0]
        return abs(Fraction(candidate) - value), bits & 1

    nearest: float = min(finite, key=distance)
    return nearest


def _step32(value: float, direction: int) -> float:
    bits = struct.unpack("i", struct.pack("f", value))[0]
    if value == 0:
        bits = 1 if direction > 0 else -(2**31) + 1
    elif (value > 0) == (direction > 0):
        bits += 1
    else:
        bits -= 1
    try:
        stepped: float = struct.unpack("f", struct.pack("i", bits))[0]
        return stepped
    except struct.error:
        return value


def _decimal(text: str, data_type: Any, exact: bool) -> Any:
    if not re.fullmatch(_decimal_shape(data_type), text):
        return _INVALID
    try:
        value = Decimal(text.strip(" \t"))
    except InvalidOperation:
        return _INVALID
    scale, precision = data_type.scale, data_type.precision
    # A value too large for the precision is invalid before it is scaled.
    if not value.is_zero() and value.adjusted() >= precision - scale:
        return _INVALID
    with localcontext() as context:
        context.prec = 2 * precision + 2
        quantum = Decimal(1).scaleb(-scale)
        try:
            scaled = value.quantize(quantum)
        except InvalidOperation:
            return _INVALID
        if scaled != value or abs(scaled) >= Decimal(10) ** (precision - scale):
            return _INVALID
    return scaled.copy_abs() if scaled.is_zero() else scaled


# Booleans.

_TRUE = ("true", "True", "TRUE", "1")
_FALSE = ("false", "False", "FALSE", "0")


def _boolean_shape(data_type: Any) -> str:
    return "^(" + "|".join((*_TRUE, *_FALSE)) + ")$"


def _boolean(text: str, data_type: Any, exact: bool) -> Any:
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return _INVALID


# Dates, timestamps and times.

_DATE = "([0-9]{4})-([0-9]{2})-([0-9]{2})"


def _date_shape(data_type: Any) -> str:
    return f"^{_SPACE}{_DATE}{_SPACE}$"


def _date(text: str, data_type: Any, exact: bool) -> Any:
    found = re.fullmatch(_date_shape(data_type), text)
    if found is None:
        return _INVALID
    return _calendar(*found.groups())


def _calendar(year: str, month: str, day: str) -> Any:
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return _INVALID


_DIGITS = {"s": 0, "ms": 3, "us": 6, "ns": 9}


def _clock(unit: str, *, hour_alone: bool) -> str:
    digits = _DIGITS[unit]
    fraction = f"(\\.[0-9]{{1,{digits}}})?" if digits else ""
    minutes = f"(:([0-9]{{2}})(:([0-9]{{2}}){fraction})?)"
    return f"([0-9]{{2}}){minutes}{'?' if hour_alone else ''}"


_OFFSET = "(Z|[+-]([01][0-9]|2[0-3])(:?[0-5][0-9])?)"


def _timestamp_shape(data_type: Any) -> str:
    clock = _clock(data_type.unit, hour_alone=True)
    if data_type.tz is None:
        return f"^{_DATE}([T ]{clock})?$"
    return f"^{_DATE}[T ]{clock}{_OFFSET}$"


def _timestamp(text: str, data_type: Any, exact: bool) -> Any:
    if not re.fullmatch(_timestamp_shape(data_type), text):
        return _INVALID
    zoned = data_type.tz is not None
    clock = "([0-9]{2})(?::([0-9]{2})(?::([0-9]{2})(?:\\.([0-9]+))?)?)?"
    found = re.fullmatch(
        f"{_DATE}(?:[T ]{clock})?{_OFFSET if zoned else ''}",
        text,
    )
    assert found is not None
    year, month, day, hour, minute, second, fraction = found.groups()[:7]
    day_of = _calendar(year, month, day)
    if day_of is _INVALID:
        return _INVALID
    of_day = _time_of(hour or "00", minute or "00", second or "00", fraction or "")
    if of_day is None:
        return _INVALID
    nanoseconds, kept = of_day
    moment = datetime.combine(day_of, kept)
    if zoned:
        offset = found.group(found.re.groups - 2)
        moment = moment.replace(tzinfo=UTC) - _offset(offset)
    if data_type.unit == "ns":
        # Nanoseconds since the epoch must fit Int64: about 1677 to 2262.
        epoch = datetime(1970, 1, 1, tzinfo=UTC if zoned else None)
        whole = (moment - epoch) // timedelta(microseconds=1) * 1000
        total = whole + nanoseconds % 1000
        return total if -(2**63) <= total < 2**63 else _INVALID
    return moment


def _offset(text: str) -> timedelta:
    if text == "Z":
        return timedelta(0)
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    hours, minutes = int(digits[:2]), int(digits[2:] or "0")
    return sign * timedelta(hours=hours, minutes=minutes)


def _time_of(
    hour: str, minute: str, second: str, fraction: str
) -> tuple[int, time] | None:
    """Nanoseconds since midnight and the time to microseconds; None if invalid."""
    h, m, s = int(hour), int(minute), int(second)
    if h > 23 or m > 59 or s > 59:
        return None
    nanoseconds = int(fraction.ljust(9, "0")) if fraction else 0
    total = ((h * 60 + m) * 60 + s) * 10**9 + nanoseconds
    return total, time(h, m, s, nanoseconds // 1000)


def _time_shape(data_type: Any) -> str:
    return f"^{_SPACE}{_clock(data_type.unit, hour_alone=False)}{_SPACE}$"


def _time(text: str, data_type: Any, exact: bool) -> Any:
    if not re.fullmatch(_time_shape(data_type), text):
        return _INVALID
    found = re.fullmatch(
        f"{_SPACE}([0-9]{{2}}):([0-9]{{2}})(?::([0-9]{{2}})(?:\\.([0-9]+))?)?{_SPACE}",
        text,
    )
    assert found is not None
    hour, minute, second, fraction = found.groups()
    clock = _time_of(hour, minute, second or "00", fraction or "")
    if clock is None:
        return _INVALID
    nanoseconds, kept = clock
    return nanoseconds if data_type.unit == "ns" else kept


def _text(text: str, data_type: Any, exact: bool) -> Any:
    return text


type _Rule = Callable[[str, pa.DataType, bool], Any]

_RULES: dict[str, _Rule] = {
    "integer": _integer,
    "float": _float,
    "decimal": _decimal,
    "boolean": _boolean,
    "date": _date,
    "timestamp": _timestamp,
    "time": _time,
    "text": _text,
}

_SHAPES: dict[str, Callable[[pa.DataType], str]] = {
    "integer": _integer_shape,
    "float": _float_shape,
    "decimal": _decimal_shape,
    "boolean": _boolean_shape,
    "date": _date_shape,
    "timestamp": _timestamp_shape,
    "time": _time_shape,
}


def _rule_of(data_type: Any) -> _Rule | None:
    return _RULES.get(_family(data_type))


# Conversions, value by value, of text known to have the right shape, for
# what the whole-array readings below leave undecided: each gives what the
# rule gives, or _INVALID, for every candidate.


def _floats(candidates: list[str], data_type: Any, exact: bool) -> list[Any]:
    # Arrow reads a float as its CSV reader does, once the shape is known;
    # the words are written as Arrow reads them.
    text = pc.utf8_lower(pc.utf8_trim(pa.array(candidates, pa.large_string()), " \t"))
    text = pc.replace_substring_regex(text, "^\\+", "")
    text = pc.replace_substring_regex(text, "infinity$", "inf")
    values = text.cast(data_type)
    if not exact:
        return values.to_pylist()
    # Exact: a value is unchanged when its float's shortest text, which
    # Arrow writes, is the same number. Most values are that text already,
    # and a plain value of at most 15 characters always reads back; only the
    # rest are checked one by one.
    unchanged = pc.equal(text, values.cast(pa.large_string()))
    plain: Any = pc.and_(
        pc.less_equal(pc.binary_length(text), pa.scalar(15)),
        pc.invert(pc.match_substring(text, "e")),
    )
    either: Any = pc.or_(unchanged, plain)
    quick = pc.fill_null(either, False).to_pylist()
    return [
        value if fine else _float(candidate, data_type, exact)
        for value, fine, candidate in zip(
            values.to_pylist(), quick, candidates, strict=True
        )
    ]


def _where(mask: Any, strings: Any) -> Any:
    return pc.if_else(mask, strings, pa.scalar(None, pa.large_string()))


# Whole-array readings, of text known to have the right shape or missing:
# the values and where they fit, or None to read value by value instead.

type _Read = tuple[Any, Any] | None


def _integer_array(text: Any, data_type: Any, exact: bool) -> _Read:
    if pc.any(pc.match_substring(text, "x", ignore_case=True)).as_py():
        return None  # hexadecimal digits are a bit pattern, read one by one
    try:
        wide = pc.utf8_trim(text, " \t").cast(pa.decimal128(38, 0))
    except (pa.ArrowInvalid, ValueError):
        return None
    bits = data_type.bit_width
    signed = pa.types.is_signed_integer(data_type)
    low, high = (
        (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1) if signed else (0, 2**bits - 1)
    )
    bound = pa.decimal128(38, 0)
    fits = pc.and_(
        pc.greater_equal(wide, pa.scalar(Decimal(low), bound)),
        pc.less_equal(wide, pa.scalar(Decimal(high), bound)),
    )
    return pc.if_else(fits, wide, pa.scalar(None, bound)).cast(data_type), fits


def _float_array(text: Any, data_type: Any, exact: bool) -> _Read:
    if exact:
        return None
    written = pc.utf8_lower(pc.utf8_trim(text, " \t"))
    written = pc.replace_substring_regex(written, "^\\+", "")
    written = pc.replace_substring_regex(written, "infinity$", "inf")
    values = written.cast(data_type)
    return values, pc.is_valid(values)


def _boolean_array(text: Any, data_type: Any, exact: bool) -> _Read:
    truth = pc.is_in(text, pa.array(_TRUE, pa.large_string()))
    return pc.if_else(pc.is_valid(text), truth, pa.scalar(None, pa.bool_())), (
        pc.is_valid(text)
    )


def _date_array(text: Any, data_type: Any, exact: bool) -> _Read:
    trimmed = pc.utf8_trim(text, " \t")
    days, real = _calendar_days(trimmed)
    return days.cast(pa.date32()), real


def _calendar_days(text: Any) -> tuple[Any, Any]:
    """The days ``YYYY-MM-DD`` text names, and where it names a real date.

    Arrow moves a date the calendar has not, such as February 30, to a real
    one; written back, it is not the same text. The year 0 is not a date.
    """
    moments = pc.strptime(text, format="%Y-%m-%d", unit="s", error_is_null=True)
    written = pc.strftime(moments, format="%Y-%m-%d")
    real = pc.and_(pc.equal(written, text), pc.invert(pc.starts_with(text, "0000")))
    return moments, pc.fill_null(real, False)


def _decimal_array(text: Any, data_type: Any, exact: bool) -> _Read:
    # Arrow's cast refuses any value that does not fit or would round, so if
    # it takes them all, they are all valid.
    try:
        values = pc.utf8_trim(text, " \t").cast(data_type)
    except (pa.ArrowInvalid, ValueError):
        return None
    return values, pc.is_valid(values)


def _timestamp_array(text: Any, data_type: Any, exact: bool) -> _Read:
    _, real = _calendar_days(pc.utf8_slice_codeunits(text, 0, 10))
    real = pc.and_(real, pc.is_valid(text))
    try:
        values = _where(real, text).cast(data_type)
    except (pa.ArrowInvalid, ValueError):
        return None
    return values, pc.and_(real, pc.is_valid(values))


_ARRAYS: dict[str, Callable[[Any, Any, bool], _Read]] = {
    "integer": _integer_array,
    "float": _float_array,
    "boolean": _boolean_array,
    "date": _date_array,
    "decimal": _decimal_array,
    "timestamp": _timestamp_array,
}


_VECTORS: dict[str, Callable[[list[str], pa.DataType, bool], list[Any]]] = {
    "float": _floats,
}


def _array(values: list[Any], data_type: Any) -> pa.Array[Any]:
    built: Any
    nanoseconds = pa.types.is_timestamp(data_type) or pa.types.is_time64(data_type)
    if nanoseconds and data_type.unit == "ns":
        # Python holds neither to the nanosecond; the rules give integers.
        built = pa.array(values, pa.int64()).cast(data_type)
    elif pa.types.is_timestamp(data_type) and data_type.tz is not None:
        built = pa.array(values, pa.timestamp(data_type.unit, tz="UTC")).cast(data_type)
    else:
        built = pa.array(values, data_type)
    array: pa.Array[Any] = built
    return array
