"""Deliveries: how a run finds one, and what is expected of it.

A suite with a ``delivery=`` first decides the delivery, in order: is it
there, can it be read, are its columns as expected, does it hold enough rows.
Only then do its row checks run. How a delivery is found depends on the
source, so each way of finding one is an ``Availability`` adapter.
Adapters use only the small capabilities sources offer here, never source
classes, so a new adapter is a new class, and nothing else changes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import arrow, ir
from quollara.core.dataset import Dataset
from quollara.core.errors import Detail, SuiteDefinitionError
from quollara.core.reasons import StoppedBy, check_code
from quollara.core.result import (
    Column,
    DeliveryDefinition,
    DeliveryResult,
    DeliveryStep,
    Scalar,
    SchemaMismatch,
    SourceFile,
    SourceInfo,
    Status,
    problem_of,
)
from quollara.core.words import in_words, listed

type DeliveryKind = Literal["file", "folder", "table"]
"""What a source holds, as adapters tell it: one file, a folder of files, or
rows in a table (a table, a DataFrame, data in memory)."""

_KINDS: dict[DeliveryKind, str] = {
    "file": "a file",
    "folder": "a folder of files",
    "table": "a table",
}


@runtime_checkable
class Deliverable(Protocol):
    """A source that says what it holds, so adapters can tell if they apply."""

    @property
    def delivery_kind(self) -> DeliveryKind:
        """``"file"``, ``"folder"`` or ``"table"``."""
        ...


@dataclass(frozen=True, slots=True)
class Finding:
    """Why a delivery step failed: a reason code, words, and facts.

    Attributes:
        reason: A code from ``quollara.core.reasons``, such as
            ``"file_missing"``.
        message: What was found, in words, for people.
        details: Facts about it, under the keys the code's catalogue entry
            lists, such as ``{"rows": 2}``.
    """

    reason: str
    message: str
    details: Mapping[str, Detail] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the code and copies the details.

        Raises:
            ValueError: If the reason is not written as a code, or the
                message is empty.
        """
        check_code(self.reason)
        if not self.message:
            raise ValueError("a finding says what was found")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))


@dataclass(frozen=True, slots=True)
class Looked:
    """What a source found where a delivery should be, before reading it.

    Attributes:
        looked_in: Where it looked: a path, or a URL without its query.
        found: What is there, such as each file; empty if nothing is.
        missing: Why nothing is there, in words, such as ``"no file
            /data/orders.csv"``; None when something is.
        reason: Why nothing is there, as a reason code, such as
            ``"file_missing"``; given exactly when ``missing`` is.
    """

    looked_in: str
    found: tuple[SourceFile, ...] = ()
    missing: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        """Validates that it says why, exactly when nothing is there.

        Raises:
            ValueError: If ``missing`` is given with something found, or
                missing with nothing found; or ``reason`` is not given
                exactly with ``missing``, or is not written as a code.
        """
        object.__setattr__(self, "found", tuple(self.found))
        if bool(self.found) == (self.missing is not None):
            raise ValueError("missing says why nothing is there, and only then")
        if (self.reason is None) != (self.missing is None):
            raise ValueError("a reason is given with missing, and only then")
        if self.reason is not None:
            check_code(self.reason)

    @property
    def finding(self) -> Finding | None:
        """Why nothing is there, as a finding; None when something is."""
        if self.missing is None or self.reason is None:
            return None
        return Finding(self.reason, self.missing)

    @property
    def there(self) -> bool:
        """True if something is there."""
        return bool(self.found)


@runtime_checkable
class Lookable(Protocol):
    """A source that can look where its data should be, without reading it."""

    def look(self) -> Looked:
        """Looks for the data, reading none of it.

        Returns:
            What is there, or why nothing is.

        Raises:
            SourceError: If it could not look, such as for a permission or a
                network failure. Not being there is not an error.
        """
        ...


@runtime_checkable
class Partitioned(Protocol):
    """A source whose files are named for column values, such as by day."""

    @property
    def partition_columns(self) -> Mapping[str, pa.DataType]:
        """The columns file and folder names hold, with their types."""
        ...

    def partition(self, values: Mapping[str, Scalar]) -> Dataset:
        """Returns the part named for these values, as a dataset of its own.

        Its rows are those of the files for these values, each with the
        values as columns. Creating it reads nothing.
        """
        ...


class Availability(ABC):
    """How a run finds a delivery, and when it is there.

    Subclasses are the adapters in ``quollara.delivery``. Each says which
    kinds of source it applies to and how it decides; the run calls these
    methods in order, and knows nothing else about the adapter.

    Attributes:
        kind: The adapter's name in records, such as ``"file_partition"``.
        version: The version of its meaning; a change to how it decides
            changes it.
        applies_to: The kinds of source it applies to.
        whole_source: Whether the delivery is everything the run reads, so
            that what the read says, such as when the data was written, is
            about the delivery. False for part of a table.
    """

    kind: ClassVar[str]
    version: ClassVar[str] = "1"
    applies_to: ClassVar[frozenset[DeliveryKind]]
    whole_source: ClassVar[bool] = True

    _known: ClassVar[list[type[Availability]]] = []

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Registers each adapter, so a refusal can name those that apply."""
        super().__init_subclass__(**kwargs)
        Availability._known.append(cls)

    def parameters(self) -> Mapping[str, Scalar]:
        """The values this run looks for, by name; none by default."""
        return {}

    @abstractmethod
    def statement(self, dataset: str) -> str:
        """What the delivery is expected to be, in words.

        Args:
            dataset: The dataset's name, such as ``"trips"``.
        """

    def selection(self) -> ir.Expr | None:
        """The condition that selects the delivery's rows; None for every row."""
        return None

    def check(self, dataset: Dataset) -> None:
        """Refuses a dataset the adapter does not apply to, before any read.

        Raises:
            SuiteDefinitionError: Naming what the dataset is, and the
                adapters that apply to it.
        """
        kind = dataset.delivery_kind if isinstance(dataset, Deliverable) else None
        if kind in self.applies_to:
            return
        applying = self.applies_to
        said = " or ".join(_KINDS[kind] for kind in sorted(applying))
        name = f"qa.delivery.{type(self).__name__}"
        if kind is None:
            raise SuiteDefinitionError(
                f"delivery: {name} applies to {said}; {type(dataset).__name__} "
                "gives no delivery to look for, so no adapter applies to it"
            )
        others = [
            f"qa.delivery.{adapter.__name__}()"
            for adapter in Availability._known
            if kind in getattr(adapter, "applies_to", ())
            and not adapter.__name__.startswith("_")
        ]
        instead = f"; use {' or '.join(others)}" if others else ""
        raise SuiteDefinitionError(
            f"delivery: {name} applies to {said}, and {dataset.name!r} is "
            f"{_KINDS[kind]}{instead}"
        )

    def source(self, dataset: Dataset) -> Dataset:
        """The dataset to look at and read; the suite's own by default."""
        return dataset

    def look(self, dataset: Dataset) -> Looked | None:
        """Looks for the delivery before reading it, where the source can.

        Returns:
            What was found, or None for a source that is found by reading
            it, such as a table.

        Raises:
            SourceError: If the source could not look.
        """
        return dataset.look() if isinstance(dataset, Lookable) else None

    def judge(self, looked: Looked) -> Finding | None:
        """Decides from what was found; returns why it is not there, or None.

        Raises:
            SourceError: If what was found cannot decide it, such as a file
                whose place does not say when it was written.
        """
        return looked.finding

    def judge_rows(self, rows: int) -> Finding | None:
        """Decides from the rows read; returns why it is not there, or None."""
        return None


@dataclass(frozen=True, init=False)
class Schema:
    """The columns a delivery is expected to have, in order, with their types.

    Example:
        ```python
        qa.Schema([("pickup_zone", pa.string()), ("passenger_count", pa.int64())])
        qa.Schema([...], order="any", extra="allow")
        ```

    Names are exact: case and spaces count. Types compare by what they hold,
    not how it is stored: ``string`` and ``large_string`` are the same, as
    are timestamps of any unit with the same time zone; integer width,
    float width, decimal precision and scale, and time zones count. A CSV
    file's columns are text unless its format declares their types, as
    ``qa.formats.Csv(schema=...)`` does; a value that cannot be read as its
    declared type fails the schema as invalid values.

    Attributes:
        columns: The expected columns, as ``(name, type)`` pairs, in order.
        order: ``"exact"``: the columns are in this order; ``"any"``: in any.
        extra: ``"fail"``: no other column; ``"allow"``: others may follow.
    """

    columns: tuple[tuple[str, pa.DataType], ...]
    order: Literal["exact", "any"]
    extra: Literal["fail", "allow"]

    def __init__(
        self,
        columns: Sequence[tuple[str, pa.DataType]] | pa.Schema,
        *,
        order: Literal["exact", "any"] = "exact",
        extra: Literal["fail", "allow"] = "fail",
    ) -> None:
        """Declares the expected columns.

        Raises:
            TypeError: If a column is not a ``(name, type)`` pair of text and
                a pyarrow type.
            ValueError: If there are no columns, a name is empty or repeated,
                or ``order`` or ``extra`` is unknown.
        """
        pairs: list[tuple[str, pa.DataType]] = []
        given: Any = columns
        items = (
            [(f.name, f.type) for f in given] if isinstance(given, pa.Schema) else given
        )
        if isinstance(items, str | Mapping) or not isinstance(items, Sequence):
            raise TypeError("columns must be a list of (name, type) pairs")
        for index, item in enumerate(items):
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError(f"columns[{index}] is not a (name, type) pair")
            name, data_type = item
            if not isinstance(name, str):
                raise TypeError(f"columns[{index}]: a column's name must be text")
            if not name:
                raise ValueError(f"columns[{index}]: a column's name must not be empty")
            if not isinstance(data_type, pa.DataType):
                raise TypeError(
                    f"columns[{index}] ({name!r}): {type(data_type).__name__} is "
                    "not a pyarrow type such as pa.int64()"
                )
            pairs.append((name, data_type))
        if not pairs:
            raise ValueError("a schema needs at least one column")
        names = [name for name, _ in pairs]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"columns repeat {', '.join(map(repr, repeated))}")
        if order not in ("exact", "any"):
            raise ValueError(f"order is 'exact' or 'any', not {order!r}")
        if extra not in ("fail", "allow"):
            raise ValueError(f"extra is 'fail' or 'allow', not {extra!r}")
        object.__setattr__(self, "columns", tuple(pairs))
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "extra", extra)

    @property
    def recorded(self) -> tuple[Column, ...]:
        """The expected columns, as records hold them."""
        return columns_of(self.columns)

    def statement(self) -> str:
        """What the schema expects, in words.

        The first five columns are named with their types, then how many
        more there are, as rules list their values; the record keeps every
        column in the delivery's definition.
        """
        named = listed(
            self.columns,
            write=lambda column: f"{column[0]} ({arrow.type_name(column[1])})",
        )
        ordered = "in this order" if self.order == "exact" else "in any order"
        others = "and no others" if self.extra == "fail" else "and maybe others"
        return f"has the columns {named}, {ordered}, {others}"

    def mismatches(
        self,
        observed: pa.Schema,
        *,
        invalid: Mapping[str, tuple[int, int, str]] | None = None,
        ignored: frozenset[str] = frozenset(),
    ) -> tuple[SchemaMismatch, ...]:
        """Returns every way the observed columns differ from the expected ones.

        Args:
            observed: The columns read, in order, of the types the checks
                see.
            invalid: For a column read from text, its invalid values: how
                many, of how many, and what a valid value is.
            ignored: Columns the source adds, such as those a folder's
                layout reads from names; compared only if expected.

        Returns:
            Each mismatch, in the order: missing columns, extra columns,
            types, invalid values, order. Empty if there is none.
        """
        invalid = invalid or {}
        expected = dict(self.columns)
        names = [n for n in observed.names if n not in ignored or n in expected]
        found = [name for name, _ in self.columns if name in names]
        problems = [
            SchemaMismatch(
                "column_missing",
                f"missing column {name}",
                name,
                expected=arrow.type_name(kind),
            )
            for name, kind in expected.items()
            if name not in names
        ]
        if self.extra == "fail":
            problems += [
                SchemaMismatch(
                    "column_extra",
                    f"extra column {name}",
                    name,
                    observed=arrow.field_type_name(observed.field(name)),
                )
                for name in names
                if name not in expected
            ]
        for name in found:
            column = observed.field(name)
            seen = column.type
            wanted = arrow.type_name(expected[name])
            if not arrow.is_readable(column):
                # Its placeholder type is not what it holds: it matches none.
                problems.append(
                    SchemaMismatch(
                        "column_type_mismatch",
                        f"{name} is {_engine_type(column)}, which Quollara "
                        f"cannot read exactly, not {wanted}",
                        name,
                        expected=wanted,
                        observed=arrow.field_type_name(column),
                    )
                )
            elif not same_type(seen, expected[name]):
                problems.append(
                    SchemaMismatch(
                        "column_type_mismatch",
                        f"{name} is {arrow.type_name(seen)}, not {wanted}",
                        name,
                        expected=wanted,
                        observed=arrow.type_name(seen),
                    )
                )
            elif name in invalid and invalid[name][0]:
                count, values, valid = invalid[name]
                verb = "is" if count == 1 else "are"
                problems.append(
                    SchemaMismatch(
                        "column_values_invalid",
                        f"{name}: {count} of {values} values {verb} not {valid}",
                        name,
                        expected=wanted,
                        invalid=count,
                        values=values,
                    )
                )
        if self.order == "exact":
            in_order = [name for name in names if name in expected]
            if in_order != found:
                problems.append(
                    SchemaMismatch(
                        "columns_out_of_order",
                        f"columns in the order {', '.join(in_order)}, "
                        f"not {', '.join(found)}",
                        expected=", ".join(found),
                        observed=", ".join(in_order),
                    )
                )
        return tuple(problems)


def columns_of(
    columns: Sequence[tuple[str, pa.DataType]] | pa.Schema,
) -> tuple[Column, ...]:
    """Returns columns as records hold them, numbered from 1 in order.

    Args:
        columns: ``(name, type)`` pairs, or an Arrow schema.
    """
    names = (
        [(f.name, arrow.field_type_name(f)) for f in columns]
        if isinstance(columns, pa.Schema)
        else [(name, arrow.type_name(data_type)) for name, data_type in columns]
    )
    return tuple(
        Column(name, position, data_type)
        for position, (name, data_type) in enumerate(names, start=1)
    )


def _engine_type(field: pa.Field[pa.DataType]) -> str:
    # "unsupported: int4[]" names it in a record; a message says "int4[]".
    return arrow.field_type_name(field).removeprefix("unsupported: ")


def same_type(observed: pa.DataType, expected: pa.DataType) -> bool:
    """Reports whether two types hold the same values, however they are stored.

    Text, JSON, binary data and lists are the same in any of their layouts,
    dictionary-encoded or not; timestamps in any unit, with the same time
    zone. Everything else must be equal, including widths, precision, scale
    and time zones. JSON is not text. A column Quollara cannot read matches
    no type, whatever its placeholder: the schema step checks that first.
    """
    return bool(_meaning(observed) == _meaning(expected))


def _meaning(data_type: Any) -> Any:
    types = pa.types
    if types.is_dictionary(data_type):
        return _meaning(data_type.value_type)
    if arrow.is_json(data_type):
        return pa.json_()
    if _is_text(data_type):
        return pa.string()
    if types.is_binary(data_type) or types.is_large_binary(data_type):
        return pa.binary()
    if types.is_binary_view(data_type):
        return pa.binary()
    if (
        types.is_list(data_type)
        or types.is_large_list(data_type)
        or types.is_list_view(data_type)
        or types.is_large_list_view(data_type)
    ):
        return pa.list_(_meaning(data_type.value_type))
    if types.is_timestamp(data_type):
        return pa.timestamp("us", tz=data_type.tz)
    if types.is_struct(data_type):
        return pa.struct([pa.field(f.name, _meaning(f.type)) for f in data_type.fields])
    if types.is_map(data_type):
        return pa.map_(_meaning(data_type.key_type), _meaning(data_type.item_type))
    return data_type


def _is_text(data_type: Any) -> bool:
    types = pa.types
    return bool(
        types.is_string(data_type)
        or types.is_large_string(data_type)
        or types.is_string_view(data_type)
    )


_MISSING: Any = object()


@dataclass(frozen=True, kw_only=True)
class Delivery:
    """What a suite's delivery is: how to find it, and what is expected of it.

    Example:
        ```python
        qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date),
            expected_schema=qa.Schema([("pickup_zone", pa.string())]),
            min_rows=1,
        )
        ```

    A run decides it before any row check: is it there (``availability``),
    can it be read, are its columns as expected (``expected_schema``), and
    does it hold at least ``min_rows`` rows. If any of these fails, the run
    fails, and no row check runs.

    Attributes:
        availability: How to find the delivery, and when it is there: one of
            the adapters in ``quollara.delivery``.
        expected_schema: The expected columns, or None to expect none.
        min_rows: The fewest rows it must hold; 1 by default, so an empty
            delivery fails. 0 allows an empty one.
    """

    availability: Availability = field(default=_MISSING)
    expected_schema: Schema | None = None
    min_rows: int = 1

    def __post_init__(self) -> None:
        """Validates the declaration.

        Raises:
            TypeError: If ``availability`` is missing or not an adapter,
                ``expected_schema`` not a ``Schema``, or ``min_rows``
                not an integer.
            ValueError: If ``min_rows`` is negative.
        """
        if self.availability is _MISSING:
            raise TypeError(
                "Delivery needs availability=, how to find the delivery, such "
                "as qa.delivery.File() or qa.delivery.TablePartition(day=run_date)"
            )
        if not isinstance(self.availability, Availability):
            raise TypeError(
                f"availability must be an adapter from qa.delivery, got "
                f"{type(self.availability).__name__}"
            )
        if self.expected_schema is not None and not isinstance(
            self.expected_schema, Schema
        ):
            raise TypeError(
                f"expected_schema must be a qa.Schema, got "
                f"{type(self.expected_schema).__name__}"
            )
        if isinstance(self.min_rows, bool) or not isinstance(self.min_rows, int):
            raise TypeError("min_rows must be an integer")
        if self.min_rows < 0:
            raise ValueError("min_rows must not be negative")

    @property
    def definition(self) -> DeliveryDefinition:
        """The declaration, without this run's values, as records hold it."""
        schema = self.expected_schema
        return DeliveryDefinition(
            adapter=self.availability.kind,
            adapter_version=self.availability.version,
            min_rows=self.min_rows,
            expected_columns=() if schema is None else schema.recorded,
            order=None if schema is None else schema.order,
            extra=None if schema is None else schema.extra,
        )

    @property
    def version(self) -> str:
        """The full hash of the declaration, without this run's values.

        Two runs of the same declaration on different days share it.
        """
        return self.definition.version

    def statements(self, dataset: str) -> dict[StoppedBy, str]:
        """Returns what each step of the delivery expects, in words, by step.

        Args:
            dataset: The dataset's name, as reports show it.
        """
        stated: dict[StoppedBy, str] = {
            "availability": self.availability.statement(dataset),
            "readable": f"{dataset} can be read",
        }
        if self.expected_schema is not None:
            stated["expected_schema"] = f"{dataset} {self.expected_schema.statement()}"
        stated["rows"] = f"{dataset} has at least {_counted(self.min_rows)}"
        return stated


def _counted(rows: int) -> str:
    return "1 row" if rows == 1 else f"{rows} rows"


def delivery_values(values: Mapping[str, Scalar]) -> Mapping[str, ir.LiteralValue]:
    """Returns the values a delivery is for, sorted by name, once each is checked.

    Raises:
        TypeError: If a value is None, or not a value a column can hold.
    """
    checked: dict[str, ir.LiteralValue] = {}
    for name in sorted(values):
        value = values[name]
        if value is None:
            raise TypeError(f"{name}: a delivery's value must not be None")
        if not isinstance(value, _LITERALS):
            raise TypeError(
                f"{name}: {type(value).__name__} is not a value a column can "
                "hold, such as a date, a number or text"
            )
        checked[name] = value
    return MappingProxyType(checked)


def partition_condition(values: Mapping[str, Scalar]) -> ir.Expr:
    """Returns the condition that selects the rows with these column values.

    Raises:
        TypeError: If there is no value, or one is None or not a value a
            column can hold.
    """
    condition: ir.Expr | None = None
    for name, value in delivery_values(values).items():
        equal = ir.col(name).eq(value)
        condition = equal if condition is None else condition & equal
    if condition is None:
        raise TypeError("a partition needs at least one column value")
    return condition


_LITERALS = (bool, int, float, Decimal, str, date, datetime, time, timedelta)


def partition_words(values: Mapping[str, Scalar]) -> str:
    """Returns the partition's values in words, such as ``file_date is 2026-11-12``."""
    return in_words(partition_condition(values))


def what_arrived(
    availability: Availability, source: SourceInfo | None
) -> tuple[datetime | None, str | None]:
    """Returns when the delivery's data was written, and what identifies it.

    What a read says is about the delivery only when the delivery is all
    the run read: a table's last write and version say nothing of one of
    its partitions, so those are None.

    Args:
        availability: How the delivery is found.
        source: What the run found or read, if anything.

    Returns:
        The time the data was last written, and its version, such as
        ``"sha256:<digest>"``; each None where unknown.
    """
    if source is None or not availability.whole_source:
        return None, None
    version = (
        None
        if source.fingerprint_kind is None or source.fingerprint is None
        else f"{source.fingerprint_kind.value}:{source.fingerprint}"
    )
    return source.modified_at, version


class Deciding:
    """A delivery being decided by a run, one step after another.

    The run tells it what it found, in order; ``result`` gives the
    ``DeliveryResult``, with every step after the
    first that failed ``NOT_RUN``, stopped by it.
    """

    def __init__(self, delivery: Delivery, dataset: str, looked_at: datetime) -> None:
        """Starts deciding a delivery, with nothing decided yet.

        Args:
            delivery: The suite's declaration.
            dataset: The dataset's name, for the statements.
            looked_at: When the run looked. Must be timezone-aware.
        """
        self._delivery = delivery
        self._dataset = dataset
        self._looked_at = looked_at
        # Each step decided so far: its status, what was found, and why it
        # failed.
        self._outcomes: list[tuple[Status, str | None, Finding | None]] = []
        self._mismatches: tuple[SchemaMismatch, ...] = ()
        self._rows: int | None = None

    @property
    def failed(self) -> bool:
        """True once a step has failed."""
        return any(status is Status.FAILED for status, _, _ in self._outcomes)

    def there(self) -> None:
        """Decides that the delivery is there, as a look found it.

        The rest is decided once it is read; if the read stops the run, the
        rest stays ``NOT_RUN``, stopped by the run.
        """
        self._outcomes = [(Status.PASSED, None, None)]

    def not_there(self, finding: Finding) -> None:
        """Decides that the delivery is not there, and why."""
        self._outcomes = [(Status.FAILED, finding.message, finding)]

    def unreadable(self, finding: Finding) -> None:
        """Decides that the delivery is there, but cannot be read, and why."""
        self._outcomes = [
            (Status.PASSED, None, None),
            (Status.FAILED, finding.message, finding),
        ]

    def read(
        self,
        schema: pa.Schema,
        rows: int,
        invalid: Mapping[str, tuple[int, int, str]],
        ignored: frozenset[str] = frozenset(),
    ) -> None:
        """Decides the rest from what was read.

        Args:
            schema: The columns read, as the checks see them.
            rows: How many rows the delivery holds.
            invalid: For each column read from text, its invalid values: how
                many, of how many, and what a valid value is.
            ignored: Columns the source adds, which the expected schema need
                not list, such as a folder's layout columns.
        """
        # Counted, so recorded even when the rows are not judged.
        self._rows = rows
        finding = self._delivery.availability.judge_rows(rows)
        if finding is not None:
            self.not_there(finding)
            return
        self._outcomes = [(Status.PASSED, None, None), (Status.PASSED, None, None)]
        if (expected := self._delivery.expected_schema) is not None:
            self._mismatches = expected.mismatches(
                schema, invalid=invalid, ignored=ignored
            )
            if self._mismatches:
                message = "; ".join(item.message for item in self._mismatches)
                self._outcomes.append(
                    (Status.FAILED, message, Finding("columns_mismatch", message))
                )
                return
            self._outcomes.append((Status.PASSED, None, None))
        least = self._delivery.min_rows
        held = f"holds {_counted(rows)}; at least {_counted(least)} expected"
        if rows >= least:
            self._outcomes.append((Status.PASSED, held, None))
        else:
            too_few = Finding("rows_too_few", held, {"rows": rows, "min_rows": least})
            self._outcomes.append((Status.FAILED, held, too_few))

    def result(self, source: SourceInfo | None) -> DeliveryResult:
        """Returns the delivery as decided so far.

        A step not decided is ``NOT_RUN``: after one that failed, stopped by
        it, and saying so; otherwise, as when the run stopped, stopped by
        the run.

        Args:
            source: What the run found or read, if anything; when it is
                the whole delivery, its write time and version are the
                delivery's.
        """
        delivery = self._delivery
        statements = delivery.statements(self._dataset)
        steps: dict[StoppedBy, DeliveryStep] = {}
        failed: StoppedBy | None = None
        problem: str | None = None
        for index, (name, statement) in enumerate(statements.items()):
            if index < len(self._outcomes):
                status, message, finding = self._outcomes[index]
                steps[name] = DeliveryStep(
                    status,
                    statement,
                    message,
                    reason=None if finding is None else finding.reason,
                    details={} if finding is None else finding.details,
                )
                if status is Status.FAILED:
                    failed = name
            else:
                if problem is None and failed is not None:
                    problem = problem_of(failed, delivery.min_rows)
                steps[name] = DeliveryStep(
                    Status.NOT_RUN, statement, problem, stopped_by=failed or "run"
                )
        schema_step = steps.get("expected_schema")
        failed_schema = schema_step is not None and schema_step.status is Status.FAILED
        written_at, data_version = what_arrived(delivery.availability, source)
        return DeliveryResult(
            definition=delivery.definition,
            parameters=delivery.availability.parameters(),
            looked_at=self._looked_at,
            availability=steps["availability"],
            readable=steps["readable"],
            expected_schema=schema_step,
            rows=steps["rows"],
            schema_mismatches=self._mismatches if failed_schema else (),
            observed_rows=self._rows,
            written_at=written_at,
            data_version=data_version,
        )
