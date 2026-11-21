"""Deliveries: how a run finds one, and what is agreed about it.

A suite with a ``delivery=`` first decides the delivery, in order: is it
there, can it be read, are its columns as agreed, does it hold enough rows.
Only then do its row checks run. How a delivery is found depends on the
source, so each way of finding one is an :class:`Availability` adapter.
Adapters use only the small capabilities sources offer here, never source
classes, so a new adapter is a new class, and nothing else changes.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.definition import canonical_json
from quollara.core.errors import Detail, SuiteDefinitionError
from quollara.core.reasons import check_code
from quollara.core.result import (
    Column,
    DeliveryResult,
    Expectation,
    Found,
    Scalar,
    SchemaResult,
    Status,
)
from quollara.core.words import in_words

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
        reason: A code from :mod:`quollara.core.reasons`, such as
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
    found: tuple[Found, ...] = ()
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

    Subclasses are the adapters in :mod:`quollara.delivery`. Each says which
    kinds of source it applies to and how it decides; the run calls these
    methods in order, and knows nothing else about the adapter.

    Attributes:
        kind: The adapter's name in records, such as ``"file_partition"``.
        version: The version of its meaning; a change to how it decides
            changes it.
        applies_to: The kinds of source it applies to.
    """

    kind: ClassVar[str]
    version: ClassVar[str] = "1"
    applies_to: ClassVar[frozenset[DeliveryKind]]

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
            dataset: The dataset's name, such as ``"holdings"``.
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
    """The columns a delivery is agreed to have, in order, with their types.

    Example::

        qa.Schema([("account_id", pa.string()), ("quantity", pa.int64())])
        qa.Schema([...], order="any", extra="allow")

    Names are exact: case and spaces count. Types compare by what they hold,
    not how it is stored: ``string`` and ``large_string`` are the same, as
    are timestamps of any unit with the same time zone; integer width,
    float width, decimal precision and scale, and time zones count. A file
    whose columns have no types of their own, as CSV's, is read as these
    types; a value that cannot be read as its column's type fails the
    schema.

    Attributes:
        columns: The agreed columns, as ``(name, type)`` pairs, in order.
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
        """Declares the agreed columns.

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
        """The agreed columns, as records hold them."""
        return tuple(Column(name, str(data_type)) for name, data_type in self.columns)

    def statement(self) -> str:
        """What the schema agrees, in words."""
        listed = ", ".join(f"{name} ({kind})" for name, kind in self.columns)
        ordered = "in this order" if self.order == "exact" else "in any order"
        others = "and no others" if self.extra == "fail" else "and maybe others"
        return f"has the columns {listed}, {ordered}, {others}"

    def to_dict(self) -> dict[str, Any]:
        """Returns the schema as a JSON-compatible dictionary."""
        return {
            "columns": [column.to_dict() for column in self.recorded],
            "order": self.order,
            "extra": self.extra,
        }

    def differences(
        self,
        observed: pa.Schema,
        *,
        invalid: Mapping[str, tuple[int, int, str]] | None = None,
        ignored: frozenset[str] = frozenset(),
    ) -> tuple[str, ...]:
        """Returns every way the observed columns differ from the agreed ones.

        Args:
            observed: The columns read, in order, of the types the checks
                see.
            invalid: For a column read from text, its invalid values: how
                many, of how many, and what a valid value is.
            ignored: Columns the source adds, such as those a folder's
                layout reads from names; compared only if agreed.

        Returns:
            Each difference in words, in the order: missing columns, extra
            columns, types, invalid values, order. Empty if there is none.
        """
        invalid = invalid or {}
        agreed = dict(self.columns)
        names = [n for n in observed.names if n not in ignored or n in agreed]
        found = [name for name, _ in self.columns if name in names]
        problems = [f"missing column {name}" for name in agreed if name not in names]
        if self.extra == "fail":
            problems += [f"extra column {name}" for name in names if name not in agreed]
        for name in found:
            seen = observed.field(name).type
            if not same_type(seen, agreed[name]):
                problems.append(f"{name} is {seen}, not {agreed[name]}")
            elif name in invalid and invalid[name][0]:
                count, values, expected = invalid[name]
                verb = "is" if count == 1 else "are"
                problems.append(
                    f"{name}: {count} of {values} values {verb} not {expected}"
                )
        if self.order == "exact":
            in_order = [name for name in names if name in agreed]
            if in_order != found:
                problems.append(
                    f"columns in the order {', '.join(in_order)}, "
                    f"not {', '.join(found)}"
                )
        return tuple(problems)


def same_type(observed: pa.DataType, agreed: pa.DataType) -> bool:
    """Reports whether two types hold the same values, however they are stored.

    Text, binary data and lists are the same in any of their layouts,
    dictionary-encoded or not; timestamps in any unit, with the same time
    zone. Everything else must be equal, including widths, precision, scale
    and time zones.
    """
    return bool(_meaning(observed) == _meaning(agreed))


def _meaning(data_type: Any) -> Any:
    types = pa.types
    if types.is_dictionary(data_type):
        return _meaning(data_type.value_type)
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
    """What a suite's delivery is: how to find it, and what is agreed about it.

    Example::

        qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date),
            expected_schema=qa.Schema([("account_id", pa.string())]),
            min_rows=1,
        )

    A run decides it before any row check: is it there (``availability``),
    can it be read, are its columns as agreed (``expected_schema``), and
    does it hold at least ``min_rows`` rows. If any of these fails, the run
    fails, and no row check runs.

    Attributes:
        availability: How to find the delivery, and when it is there: one of
            the adapters in :mod:`quollara.delivery`.
        expected_schema: The agreed columns, or None to agree none.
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
                ``expected_schema`` not a :class:`Schema`, or ``min_rows``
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
    def version(self) -> str:
        """The full hash of the declaration, without this run's values.

        Two runs of the same declaration on different days share it.
        """
        declared = {
            "adapter": self.availability.kind,
            "adapter_version": self.availability.version,
            "expected_schema": None
            if self.expected_schema is None
            else self.expected_schema.to_dict(),
            "min_rows": self.min_rows,
        }
        return hashlib.sha256(canonical_json(declared).encode("utf-8")).hexdigest()

    def describe(self, dataset: str) -> str:
        """Returns what the delivery is expected to be, in words.

        Args:
            dataset: The dataset's name, as reports show it.
        """
        parts = [self.availability.statement(dataset), "can be read"]
        if self.expected_schema is not None:
            parts.append(self.expected_schema.statement())
        parts.append(f"has at least {_counted(self.min_rows)}")
        return "; ".join(parts)


def _counted(rows: int) -> str:
    return "1 row" if rows == 1 else f"{rows} rows"


def partition_condition(values: Mapping[str, Scalar]) -> ir.Expr:
    """Returns the condition that selects the rows with these column values.

    Raises:
        TypeError: If a value is not a literal a condition can hold, or None.
    """
    condition: ir.Expr | None = None
    for name in sorted(values):
        value = values[name]
        if value is None:
            raise TypeError(f"{name}: a partition's value must not be None")
        if not isinstance(value, _LITERALS):
            raise TypeError(
                f"{name}: {type(value).__name__} is not a value a column can "
                "hold, such as a date, a number or text"
            )
        equal = ir.col(name).eq(value)
        condition = equal if condition is None else condition & equal
    if condition is None:
        raise TypeError("a partition needs at least one column value")
    return condition


_LITERALS = (bool, int, float, Decimal, str, date, datetime, time, timedelta)


def partition_words(values: Mapping[str, Scalar]) -> str:
    """Returns the partition's values in words, such as ``file_date is 2026-11-12``."""
    return in_words(partition_condition(values))


class Deciding:
    """A delivery being decided by a run, one expectation after another.

    The run tells it what it found, in order; :meth:`result` gives the
    :class:`~quollara.core.result.DeliveryResult`, with every expectation
    after the first that failed ``NOT_RUN``, saying why.
    """

    def __init__(self, delivery: Delivery, dataset: str, looked_at: datetime) -> None:
        """Starts deciding a delivery, with nothing decided yet.

        Args:
            delivery: The suite's declaration.
            dataset: The dataset's name, for the statement.
            looked_at: When the run looked. Must be timezone-aware.
        """
        self._delivery = delivery
        self._dataset = dataset
        self._looked_at = looked_at
        self._found: tuple[Found, ...] = ()
        # Each step decided so far: its status, and why it failed.
        self._outcomes: list[tuple[Status, str | None, Finding | None]] = []
        self._differences: tuple[str, ...] = ()
        self._observed: tuple[Column, ...] | None = None
        self._rows: int | None = None

    @property
    def failed(self) -> bool:
        """True once an expectation has failed."""
        return any(status is Status.FAILED for status, _, _ in self._outcomes)

    def found(self, found: Sequence[Found]) -> None:
        """Keeps what was found where the delivery should be."""
        self._found = tuple(found)

    def there(self) -> None:
        """Decides that the delivery is there, as a look found it.

        The rest is decided once it is read; if the read stops the run, the
        rest stays ``NOT_RUN``.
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
            ignored: Columns the source adds, which the agreed schema need
                not list, such as a folder's layout columns.
        """
        self._observed = tuple(Column(f.name, str(f.type)) for f in schema)
        # Counted, so recorded even when the rows are not judged.
        self._rows = rows
        finding = self._delivery.availability.judge_rows(rows)
        if finding is not None:
            self.not_there(finding)
            return
        self._outcomes = [(Status.PASSED, None, None), (Status.PASSED, None, None)]
        if (agreed := self._delivery.expected_schema) is not None:
            self._differences = agreed.differences(
                schema, invalid=invalid, ignored=ignored
            )
            if self._differences:
                message = "; ".join(self._differences)
                self._outcomes.append(
                    (Status.FAILED, message, Finding("columns_differ", message))
                )
                return
            self._outcomes.append((Status.PASSED, None, None))
        least = self._delivery.min_rows
        held = f"holds {_counted(rows)}; at least {_counted(least)} agreed"
        if rows >= least:
            self._outcomes.append((Status.PASSED, held, None))
        else:
            too_few = Finding("rows_too_few", held, {"rows": rows, "min_rows": least})
            self._outcomes.append((Status.FAILED, held, too_few))

    def result(self) -> DeliveryResult:
        """Returns the delivery as decided so far.

        An expectation not decided is ``NOT_RUN``: after one that failed,
        saying which; otherwise, as when the run stopped, without a reason.
        """
        delivery = self._delivery
        agreed = delivery.expected_schema
        names = ["is not there", "cannot be read"]
        if agreed is not None:
            names.append("is not as agreed")
        names.append("")
        outcomes: list[Expectation] = []
        after: str | None = None
        for index in range(len(names)):
            if index < len(self._outcomes):
                status, message, finding = self._outcomes[index]
                outcomes.append(
                    Expectation(
                        status,
                        message,
                        reason=None if finding is None else finding.reason,
                        details={} if finding is None else finding.details,
                    )
                )
                if status is Status.FAILED:
                    after = f"the delivery {names[index]}"
            else:
                outcomes.append(Expectation(Status.NOT_RUN, after))
        schema = None
        if agreed is not None:
            schema = SchemaResult(
                outcomes[2],
                agreed.recorded,
                agreed.order,
                agreed.extra,
                self._differences if outcomes[2].status is Status.FAILED else (),
            )
        availability = delivery.availability
        return DeliveryResult(
            adapter=availability.kind,
            adapter_version=availability.version,
            version=delivery.version,
            statement=availability.statement(self._dataset),
            parameters=availability.parameters(),
            looked_at=self._looked_at,
            availability=outcomes[0],
            found=self._found,
            readable=outcomes[1],
            expected_schema=schema,
            observed_schema=self._observed,
            min_rows=delivery.min_rows,
            rows=outcomes[-1],
            observed_rows=self._rows,
        )
