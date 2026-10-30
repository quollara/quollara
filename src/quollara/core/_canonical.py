"""Typed declaration encoding, independent of runtime and presentation.

Only explicitly supported types are encoded. No arbitrary object is inspected
for a serialization method, converted to text, or executed.
"""

from __future__ import annotations

import dataclasses
import struct
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, NoReturn
from zoneinfo import ZoneInfo

import pyarrow as pa

from quollara.core import ir
from quollara.core.definition import _dumps
from quollara.core.errors import ErrorType, SuiteDefinitionError

NODE_NAMES = [
    "Col",
    "Field",
    "ListLen",
    "ListGet",
    "Element",
    "ListAll",
    "ListAny",
    "IsNull",
    "Not",
    "And",
    "Or",
    "Lit",
    "Compare",
    "Near",
    "IsIn",
    "Between",
    "RegexMatch",
    "StrLen",
    "IsValidDate",
    "Add",
    "Parse",
    "Fails",
    "CountTrue",
    "IsDuplicated",
    "RowCount",
    "Count",
    "CountWhere",
    "CountInvalid",
    "NUnique",
    "Minimum",
    "Maximum",
    "Mean",
]
NODES = {getattr(ir, name): name for name in NODE_NAMES}


def dumps(value: Any) -> str:
    """Returns the strict canonical JSON byte representation as text."""
    return _dumps(value)


def _refuse(path: str, reason: str) -> NoReturn:
    """Names a declaration location without printing its value."""
    raise SuiteDefinitionError(
        f"{path}: {reason}; use supported plain Python values or IR.",
        error_type=ErrorType.INVALID_DEFINITION,
    )


def _arrow_type(value: pa.DataType, path: str) -> dict[str, Any]:
    """Encodes supported Arrow types independently of their display text."""
    for name in (
        "null",
        "bool_",
        "int8",
        "int16",
        "int32",
        "int64",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "float16",
        "float32",
        "float64",
        "string",
        "large_string",
        "binary",
        "large_binary",
        "date32",
        "date64",
    ):
        if value == getattr(pa, name)():
            return {"name": name}
    if pa.types.is_timestamp(value):
        return {"name": "timestamp", "unit": value.unit, "timezone": value.tz}
    if pa.types.is_decimal(value):
        return {
            "name": "decimal",
            "bits": value.bit_width,
            "precision": value.precision,
            "scale": value.scale,
        }
    if pa.types.is_time(value) or pa.types.is_duration(value):
        return {
            "name": "duration" if pa.types.is_duration(value) else "time",
            "bits": value.bit_width,
            "unit": value.unit,
        }
    _refuse(path, "unsupported Arrow type; use a primitive, temporal, or decimal type")


def _zone(value: Any, path: str) -> Any:
    """Records standard timezone identity; refuses arbitrary timezone objects."""
    if value is None:
        return None
    if type(value) is ZoneInfo:
        return {"kind": "zoneinfo", "key": value.key}
    if type(value) is timezone:
        offset = value.utcoffset(None)
        return {
            "kind": "offset",
            "offset": encode(offset, path),
            "name": value.tzname(None),
        }
    _refuse(path, "unsupported timezone class")


def encode(
    value: Any, path: str = "field", active: frozenset[int] = frozenset()
) -> Any:
    """Encodes declared data structurally, retaining scalar and container types."""
    kind = type(value)
    if value is None:
        return {"type": "null"}
    if kind is bool:
        return {"type": "boolean", "value": value}
    if kind is int:
        return {"type": "integer", "value": str(value)}
    if kind is float:
        return {"type": "float64", "bits": struct.pack(">d", value).hex()}
    if kind is Decimal:
        return {"type": "decimal", "value": str(value)}
    if kind is str:
        try:
            value.encode("utf-8")
        except UnicodeError:
            _refuse(path, "text is not valid Unicode")
        return {"type": "string", "value": value}
    if kind is bytes:
        return {"type": "bytes", "hex": value.hex()}
    if kind in (datetime, time):
        return {
            "type": kind.__name__,
            "value": value.isoformat(),
            "fold": value.fold,
            "zone": _zone(value.tzinfo, path),
        }
    if kind is date:
        return {"type": "date", "value": value.isoformat()}
    if kind is timedelta:
        return {
            "type": "duration",
            "days": value.days,
            "seconds": value.seconds,
            "microseconds": value.microseconds,
        }
    if isinstance(value, Enum):
        return {
            "type": "enum",
            "class": f"{kind.__module__}.{kind.__qualname__}",
            "value": encode(value.value, path),
        }
    if isinstance(value, pa.DataType):
        return {"type": "arrow", "value": _arrow_type(value, path)}
    if id(value) in active:
        _refuse(path, "cyclic declaration")
    active = active | {id(value)}
    if kind in NODES:
        fields = {}
        for field in dataclasses.fields(value):
            item = getattr(value, field.name)
            if kind is ir.Element and field.name == "binding" and item is not None:
                _refuse(path, "unclosed element binding")
            part = encode(item, f"{path}.{field.name}", active)
            if kind is ir.IsIn and field.name == "values":
                part["items"] = sorted(part["items"], key=dumps)
            if field.default is not dataclasses.MISSING and part == encode(
                field.default, path
            ):
                continue
            fields[field.name] = part
        return {"type": "ir", "node": NODES[kind], "fields": fields}
    if kind in (tuple, list, set, frozenset):
        items = [encode(item, f"{path}[]", active) for item in value]
        if kind in (set, frozenset):
            items.sort(key=dumps)
        return {"type": kind.__name__, "items": items}
    if kind is dict:
        # Preserve arbitrary user mapping order: custom Python can observe it.
        return {
            "type": "dict",
            "items": [
                [encode(key, path, active), encode(item, path, active)]
                for key, item in value.items()
            ],
        }
    _refuse(path, f"unsupported {kind.__name__}")


def _object(
    properties: dict[str, Any], required: list[str] | None = None
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties) if required is None else required,
    }


def _tag(kind: str, **properties: Any) -> dict[str, Any]:
    return _object({"type": {"const": kind}, **properties})


def _dispatch(key: str, cases: dict[str, Any]) -> dict[str, Any]:
    # Select by tag before descending: a recursive oneOf tries every node's
    # children even when its node tag is wrong, making deep IR expensive.
    return {
        "type": "object",
        "required": [key],
        "properties": {key: {"enum": list(cases)}},
        "allOf": [
            {
                "if": {"required": [key], "properties": {key: {"const": name}}},
                "then": shape,
            }
            for name, shape in cases.items()
        ],
    }


def schema() -> dict[str, Any]:
    """Returns the closed definition-format-1 JSON Schema.

    The published run schema embeds these same definitions. Its digest guard
    requires a record version change if this vocabulary changes.
    """
    text = {"type": "string"}
    integer = {"type": "integer"}
    value = {"$ref": "#/$defs/canonical_value"}
    expr = {"$ref": "#/$defs/canonical_expr"}
    scalars = {
        "null": _tag("null"),
        "boolean": _tag("boolean", value={"type": "boolean"}),
        "integer": _tag(
            "integer", value={"type": "string", "pattern": r"^(0|-?[1-9][0-9]*)$"}
        ),
        "float64": _tag(
            "float64", bits={"type": "string", "pattern": "^[0-9a-f]{16}$"}
        ),
        "decimal": _tag(
            "decimal",
            value={
                "type": "string",
                "pattern": (
                    r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?(?:E[+-]?[0-9]+)?"
                    r"|Infinity|s?NaN[0-9]*)$"
                ),
            },
        ),
        "string": _tag("string", value=text),
        "bytes": _tag("bytes", hex={"type": "string", "pattern": "^(?:[0-9a-f]{2})*$"}),
        "date": _tag("date", value={"type": "string", "format": "date"}),
        "duration": _tag(
            "duration",
            days=integer,
            seconds={"type": "integer", "minimum": 0, "maximum": 86399},
            microseconds={"type": "integer", "minimum": 0, "maximum": 999999},
        ),
    }
    zone = {
        "oneOf": [
            {"type": "null"},
            _object({"kind": {"const": "zoneinfo"}, "key": text}),
            _object(
                {
                    "kind": {"const": "offset"},
                    "offset": scalars["duration"],
                    "name": text,
                }
            ),
        ]
    }
    for kind in ("datetime", "time"):
        scalars[kind] = _tag(kind, value=text, fold={"enum": [0, 1]}, zone=zone)
    primitive_names = [
        "null",
        "bool_",
        "int8",
        "int16",
        "int32",
        "int64",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "float16",
        "float32",
        "float64",
        "string",
        "large_string",
        "binary",
        "large_binary",
        "date32",
        "date64",
    ]
    arrow = {
        "oneOf": [
            _object({"name": {"enum": primitive_names}}),
            _object(
                {
                    "name": {"const": "timestamp"},
                    "unit": {"enum": ["s", "ms", "us", "ns"]},
                    "timezone": {"type": ["string", "null"]},
                }
            ),
            _object(
                {
                    "name": {"const": "decimal"},
                    "bits": {"enum": [32, 64, 128, 256]},
                    "precision": {"type": "integer", "minimum": 1, "maximum": 76},
                    "scale": integer,
                }
            ),
            _object(
                {
                    "name": {"enum": ["time", "duration"]},
                    "bits": {"enum": [32, 64]},
                    "unit": {"enum": ["s", "ms", "us", "ns"]},
                }
            ),
        ]
    }
    collections = [
        _tag(kind, items={"type": "array", "items": value})
        for kind in ("tuple", "list", "set", "frozenset")
    ]
    containers = [
        *collections,
        _tag(
            "dict",
            items={
                "type": "array",
                "items": {
                    "type": "array",
                    "prefixItems": [value, value],
                    "items": False,
                    "minItems": 2,
                },
            },
        ),
        _tag("enum", **{"class": text, "value": value}),
        _tag("arrow", value=arrow),
    ]
    expressions = _tag("tuple", items={"type": "array", "items": expr})
    field_types: dict[str, dict[str, Any]] = {
        "Col": {"name": scalars["string"]},
        "Field": {"operand": expr, "name": scalars["string"]},
        "ListLen": {"operand": expr},
        "ListGet": {"operand": expr, "index": scalars["integer"]},
        "Element": {"depth": scalars["integer"], "binding": scalars["null"]},
        "ListAll": {"operand": expr, "predicate": expr},
        "ListAny": {"operand": expr, "predicate": expr},
        "IsNull": {"operand": expr},
        "Not": {"operand": expr},
        "And": {"left": expr, "right": expr},
        "Or": {"left": expr, "right": expr},
        "Lit": {
            "value": {
                "oneOf": [
                    item
                    for name, item in scalars.items()
                    if name not in ("null", "bytes")
                ]
            }
        },
        "Compare": {"op": containers[-2], "left": expr, "right": expr},
        "Near": {
            "left": expr,
            "right": expr,
            "within": {"oneOf": [scalars["integer"], scalars["float64"]]},
        },
        "IsIn": {"operand": expr, "values": expressions},
        "Between": {"operand": expr, "low": expr, "high": expr},
        "RegexMatch": {"operand": expr, "pattern": scalars["string"]},
        "StrLen": {"operand": expr},
        "IsValidDate": {"operand": expr, "format": scalars["string"]},
        "Add": {"left": expr, "right": expr},
        "Parse": {
            "operand": expr,
            "data_type": containers[-1],
            "exact": scalars["boolean"],
        },
        "Fails": {"operands": expressions},
        "CountTrue": {"predicates": expressions},
        "IsDuplicated": {"operands": expressions},
        "RowCount": {},
        "Count": {"operand": expr},
        "CountWhere": {"predicate": expr},
        "CountInvalid": {},
        "NUnique": {"operand": expr},
        "Minimum": {"operand": expr},
        "Maximum": {"operand": expr},
        "Mean": {"operand": expr},
    }
    expressions_schema: dict[str, Any] = {}
    aggregates_schema: dict[str, Any] = {}
    for node_type, name in NODES.items():
        required = [
            field.name
            for field in dataclasses.fields(node_type)
            if field.default is dataclasses.MISSING
        ]
        node_schema = _tag(
            "ir", node={"const": name}, fields=_object(field_types[name], required)
        )
        (aggregates_schema if issubclass(node_type, ir.Agg) else expressions_schema)[
            name
        ] = node_schema
    definitions = {
        "canonical_value": _dispatch(
            "type",
            {
                **scalars,
                **{shape["properties"]["type"]["const"]: shape for shape in containers},
                "ir": _dispatch("node", {**expressions_schema, **aggregates_schema}),
            },
        ),
        "canonical_expr": _dispatch("node", expressions_schema),
        "canonical_agg": _dispatch("node", aggregates_schema),
    }
    result = _object(
        {
            "check_version": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "rule_type": {"type": "string", "minLength": 1},
            "revision": {"type": "integer", "minimum": 1, "maximum": 2**63 - 1},
            "definition": _object(
                {
                    "format": {"const": 1},
                    "ir_revision": {"const": ir.REVISION},
                    "fields": {"type": "object", "additionalProperties": value},
                    "computes": {
                        "type": "object",
                        "additionalProperties": {"$ref": "#/$defs/canonical_agg"},
                    },
                    "failing_rows": {"oneOf": [scalars["null"], expr]},
                }
            ),
        }
    )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": definitions,
        **result,
    }
