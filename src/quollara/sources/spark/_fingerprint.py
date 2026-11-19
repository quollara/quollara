"""Version 1 of the unordered Spark row fingerprint, computed on the held input."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

import pyarrow as pa
from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as f
from pyspark.sql import types as t

from quollara.core.result import FingerprintCovers, FingerprintKind, SnapshotInfo


def _named_fields(dtype: t.StructType) -> list[tuple[int, t.StructField]]:
    """Sort by UTF-8 name, retaining ordinal order among duplicate names."""
    return sorted(
        enumerate(dtype.fields), key=lambda item: item[1].name.encode("utf-8")
    )


def _type_descriptor(dtype: t.DataType) -> str | list[Any]:
    """Describe named, typed values, omitting all annotations of nullability."""
    if isinstance(dtype, t.StructType):
        return [
            "struct",
            [[v.name, _type_descriptor(v.dataType)] for _, v in _named_fields(dtype)],
        ]
    if isinstance(dtype, t.MapType):
        return [
            "map",
            _type_descriptor(dtype.keyType),
            _type_descriptor(dtype.valueType),
        ]
    if isinstance(dtype, t.ArrayType):
        return ["array", _type_descriptor(dtype.elementType)]
    if isinstance(dtype, t.DecimalType):
        return ["decimal", dtype.precision, dtype.scale]
    return dtype.typeName()


def _schema_bytes(dtype: t.DataType) -> bytes:
    """Encode the type descriptor as compact UTF-8 JSON."""
    return json.dumps(
        _type_descriptor(dtype), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def _integer_bytes(value: Column, size: int) -> Column:
    """Take the low bytes of a two's-complement big-endian integer."""
    hex64 = f.lpad(f.hex(value.cast("long")), 16, "0")
    return f.unhex(f.substring(hex64, 17 - size * 2, size * 2))


def _join_bytes(values: Column) -> Column:
    """Concatenate a binary array, including the zero-element case."""
    return f.unhex(f.array_join(f.transform(values, f.hex), ""))


def _framed(payload: Column) -> Column:
    """Prefix a payload with a presence byte and four-byte length."""

    def pack(raw: Column) -> Column:
        return f.when(raw.isNull(), f.lit(bytes(5))).otherwise(
            f.concat(f.lit(b"\x01"), _integer_bytes(f.length(raw), 4), raw)
        )

    # Bind the payload once even for nested containers.
    return f.transform(f.array(payload), pack)[0]


def _encode(value: Column, dtype: t.DataType) -> Column:
    """Build the Spark expression for a framed, supported value."""
    if isinstance(dtype, t.NullType):
        return f.lit(bytes(5))
    if isinstance(dtype, t.BooleanType):
        raw = f.when(value, f.lit(b"\x01")).otherwise(f.lit(b"\x00"))
    elif isinstance(dtype, (t.ByteType, t.ShortType, t.IntegerType, t.LongType)):
        widths = {t.ByteType: 1, t.ShortType: 2, t.IntegerType: 4, t.LongType: 8}
        raw = _integer_bytes(value, widths[type(dtype)])
    elif isinstance(dtype, (t.FloatType, t.DoubleType)):
        # Float32 widens exactly. Canonicalize signed zero and NaN payloads.
        x = f.when(value == 0, f.lit(0.0)).otherwise(value.cast("double"))
        raw = f.format_string("%a", x).cast("binary")
    elif isinstance(dtype, t.DecimalType):
        digits = "0" * max(1, dtype.precision - dtype.scale)
        fraction = "." + "0" * dtype.scale if dtype.scale else ""
        raw = f.to_char(value, f.lit("S" + digits + fraction)).cast("binary")
    elif isinstance(dtype, (t.StringType, t.BinaryType)):
        raw = value.cast("binary")
    elif isinstance(dtype, t.DateType):
        raw = _integer_bytes(f.unix_date(value), 4)
    elif isinstance(dtype, t.TimestampType):
        raw = _integer_bytes(f.unix_micros(value), 8)
    elif isinstance(dtype, t.TimestampNTZType):
        days = f.unix_date(value.cast("date"))
        seconds = (f.hour(value) * 60 + f.minute(value)) * 60 + f.extract(
            f.lit("SECOND"), value
        )
        raw = f.concat(_integer_bytes(days, 4), _integer_bytes(seconds * 1_000_000, 8))
    elif isinstance(dtype, t.ArrayType):
        raw = _join_bytes(
            f.transform(value, lambda item: _encode(item, dtype.elementType))
        )
    elif isinstance(dtype, t.MapType):

        def entry(item: Column) -> Column:
            return f.struct(
                _encode(item.key, dtype.keyType).alias("k"),
                _encode(item.value, dtype.valueType).alias("v"),
            )

        entries = f.sort_array(f.transform(f.map_entries(value), entry))
        raw = _join_bytes(f.transform(entries, lambda item: f.concat(item.k, item.v)))
    elif isinstance(dtype, t.StructType):
        # Select by original position so repeated nested field names still work.
        positional = value.cast(
            t.StructType(
                [
                    t.StructField(f"f{i}", field.dataType, True)
                    for i, field in enumerate(dtype.fields)
                ]
            )
        )
        fields = [
            _encode(positional.getField(f"f{i}"), field.dataType)
            for i, field in _named_fields(dtype)
        ]
        raw = f.concat(*fields) if fields else f.lit(b"")
    else:
        raise ValueError(f"no exact encoding for {dtype.simpleString()}")
    return _framed(f.when(value.isNotNull(), raw))


def _digest(frame: DataFrame) -> str:
    fingerprint_kind = FingerprintKind.SPARK_ROWS_V1.value.encode("ascii")
    schema = _schema_bytes(frame.schema)
    # Expand the user columns by position. Names containing dots or stars stay literal.
    row = (
        _encode(f.struct("*"), frame.schema)
        if frame.columns
        else f.lit(b"\x01\0\0\0\0")
    )
    hashes = frame.select(f.sha2(row, 256).alias("digest"))
    words = [
        f.conv(f.substring("digest", offset + 1, 8), 16, 10).cast("decimal(38,0)")
        for offset in range(0, 64, 8)
    ]
    # Even 2**63 - 1 repeats of the largest 32-bit word fit in 38 digits.
    count, *sums = hashes.agg(f.count("*"), *(f.sum(word) for word in words)).collect()[
        0
    ]
    summary = count.to_bytes(8, "big") + b"".join(
        int(s or 0).to_bytes(16, "big") for s in sums
    )
    return hashlib.sha256(
        fingerprint_kind + b"\0" + len(schema).to_bytes(4, "big") + schema + summary
    ).hexdigest()


def fingerprint_snapshot(
    snapshot: SnapshotInfo, frame: DataFrame, schema: pa.Schema, row_id: str
) -> SnapshotInfo:
    """Adds a fingerprint of the checkpoint's user columns or an observed reason.

    Args:
        snapshot: Description of the acquired Spark read.
        frame: The held checkpoint, including its internal row ID.
        schema: The input schema, including unsupported-type markers.
        row_id: The generated identifier to exclude from the digest.

    Returns:
        A snapshot with a comparable digest or a diagnostic for the report.
        A failed optional Spark action leaves this read available for checks.
    """
    problems = []
    for field in schema:
        problem = (field.metadata or {}).get(b"quollara:unsupported")
        if problem:
            problems.append(f"{field.name}: {problem.decode()}")
    if problems:
        reason = "; ".join(problems)
    else:
        try:
            digest = _digest(frame.drop(row_id))
        except Exception as exc:
            # Spark exception text may include the plan, row values or credentials.
            reason = (
                f"Spark could not fingerprint the checkpoint ({type(exc).__name__})"
            )
        else:
            return replace(
                snapshot,
                fingerprint_kind=FingerprintKind.SPARK_ROWS_V1,
                fingerprint=digest,
                fingerprint_covers=FingerprintCovers.ROWS_READ,
            )
    return replace(
        snapshot, details={**snapshot.details, "fingerprint_unavailable_reason": reason}
    )
