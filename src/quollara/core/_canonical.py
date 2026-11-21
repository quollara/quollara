"""Write a check's declaration as readable JSON, the form its version hashes.

Values are plain JSON where JSON keeps them exactly: ``None``, ``bool``,
``int`` and ``str``. Others are an object with one key naming their type,
as the record names an observed value's type: ``{"float": "0.95"}``,
``{"decimal": "1.10"}``, ``{"date": "2025-05-08"}``. An IR node is an
object with ``"node"``, its name in the IR, and its fields; fields at their
default are left out. An enum is its value. Lists and tuples are arrays,
and sets sorted arrays; a dict is ``{"dict": {...}}``, so that no dict
reads as a tagged value or a node. Anything else is refused: no object is
converted to text or inspected for a way to serialize itself.
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, NoReturn
from zoneinfo import ZoneInfo

import pyarrow as pa

from quollara.core import ir
from quollara.core.definition import canonical_json
from quollara.core.errors import ErrorType, SuiteDefinitionError
from quollara.core.result import _text

# Names are written down, not derived from class names, so renaming a class
# never changes a version.
NODES: dict[type, str] = {
    ir.Col: "col",
    ir.Field: "field",
    ir.ListLen: "list_len",
    ir.ListGet: "list_get",
    ir.Element: "element",
    ir.ListAll: "list_all",
    ir.ListAny: "list_any",
    ir.IsNull: "is_null",
    ir.Not: "not",
    ir.And: "and",
    ir.Or: "or",
    ir.Lit: "lit",
    ir.Compare: "compare",
    ir.Near: "near",
    ir.IsIn: "is_in",
    ir.Between: "between",
    ir.RegexMatch: "regex_match",
    ir.StrLen: "str_len",
    ir.IsValidDate: "is_valid_date",
    ir.Add: "add",
    ir.Sub: "sub",
    ir.Mul: "mul",
    ir.Div: "div",
    ir.Neg: "neg",
    ir.Abs: "abs",
    ir.Parse: "parse",
    ir.Fails: "fails",
    ir.CountTrue: "count_true",
    ir.IsDuplicated: "is_duplicated",
    ir.RowCount: "row_count",
    ir.Count: "count",
    ir.CountWhere: "count_where",
    ir.CountInvalid: "count_invalid",
    ir.NUnique: "n_unique",
    ir.Minimum: "minimum",
    ir.Maximum: "maximum",
    ir.Mean: "mean",
}

_PLAIN = (
    "Use a bool, int, float, Decimal, str, date, time, datetime or timedelta, "
    "a list, tuple, set or dict of them, or an IR expression."
)


def encode(value: Any, path: str, active: frozenset[int] = frozenset()) -> Any:
    """Writes a declared value as readable JSON.

    Args:
        value: A field's value, or an IR expression.
        path: Where the value is, such as ``"mostly"`` or ``"values[]"``,
            for a refusal's message.
        active: The containers being written, to refuse a cycle.

    Returns:
        The JSON value.

    Raises:
        SuiteDefinitionError: If the value, or a value inside it, cannot be
            recorded. The message names the path and the type, never the value.
    """
    kind = type(value)
    if value is None or kind in (bool, int):
        return value
    if kind is str:
        try:
            value.encode("utf-8")
        except UnicodeError:
            _refuse(f"{path} is text that is not valid Unicode")
        return value
    if kind in (float, Decimal, date, timedelta):
        return {_TAGS[kind]: _text(value)}
    if kind in (datetime, time):
        written = {kind.__name__: _text(value)}
        zone = value.tzinfo
        if type(zone) is ZoneInfo:
            # The offset alone would not say which zone's rules apply.
            written["zone"] = zone.key
        elif zone is not None and type(zone) is not timezone:
            _refuse(
                f"{path} has a time zone of type {_kind(zone)}",
                "Use zoneinfo.ZoneInfo or datetime.timezone.",
            )
        return written
    if isinstance(value, Enum):
        return encode(value.value, path, active)
    if isinstance(value, pa.DataType):
        return {"arrow": str(value)}
    if id(value) in active:
        _refuse(f"{path} contains itself")
    active = active | {id(value)}
    if kind in NODES:
        return _node(value, path, active)
    if kind is ir.Markers:
        # A rule's own markers, such as numbers without NaN; the suite's are
        # recorded beside the definition's IR, not in it.
        return {
            "nan": value.nan,
            "empty": value.empty,
            "values": encode(value.values, f"{path}.values", active),
        }
    if kind in (list, tuple):
        return [encode(item, f"{path}[]", active) for item in value]
    if kind in (set, frozenset):
        return sorted(
            (encode(item, f"{path}[]", active) for item in value), key=canonical_json
        )
    if kind is dict:
        if any(type(key) is not str for key in value):
            _refuse(f"{path} has a key that is not text")
        return {
            "dict": {
                key: encode(item, f"{path}[]", active) for key, item in value.items()
            }
        }
    _refuse(f"{path} is of type {_kind(value)}")


def _node(value: Any, path: str, active: frozenset[int]) -> dict[str, Any]:
    written: dict[str, Any] = {"node": NODES[type(value)]}
    for field in dataclasses.fields(value):
        item = getattr(value, field.name)
        unbound = isinstance(value, ir.Element) and field.name == "binding"
        if unbound and item is not None:
            _refuse(f"{path} has an element that no list binds")
        part = encode(item, f"{path}.{field.name}", active)
        if isinstance(value, ir.IsIn) and field.name == "values":
            part = sorted(part, key=canonical_json)
        if field.default is not dataclasses.MISSING and part == encode(
            field.default, path
        ):
            continue
        written[field.name] = part
    return written


_TAGS: dict[type, str] = {
    float: "float",
    Decimal: "decimal",
    date: "date",
    timedelta: "duration",
}


def _kind(value: object) -> str:
    """Names a value's type as Python does, with its module unless built in."""
    kind = type(value)
    if kind.__module__ == "builtins":
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def _refuse(reason: str, remedy: str = _PLAIN) -> NoReturn:
    raise SuiteDefinitionError(
        f"{reason}, which a check's definition cannot record. {remedy}",
        error_type=ErrorType.INVALID_DEFINITION,
    )
