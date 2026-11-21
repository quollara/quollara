"""What happened when a suite ran, as plain data that reports render."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, Protocol, assert_never

from quollara.core.definition import CheckDefinition, suite_version
from quollara.core.errors import ChecksFailedError, Detail, ErrorType
from quollara.core.reasons import check_code

SCHEMA_VERSION = 1
"""The version of the run record's format, which the packaged schema describes."""

type Scalar = (
    bool | int | float | str | Decimal | date | datetime | time | timedelta | None
)
"""A value a check observed, or an end of the range it required.

``to_dict()`` encodes every such value as valid JSON, next to the name of its
type.
"""


class HasCheckId(Protocol):
    """Anything that identifies a check, such as the rule that defines it."""

    @property
    def check_id(self) -> str:
        """The check's ID within its suite."""
        ...


class Severity(StrEnum):
    """How a violated rule affects the outcome of a run."""

    ERROR = "error"
    """A violation fails the run."""

    WARN = "warn"
    """A violation is reported as a warning and the run still passes."""


class Status(StrEnum):
    """The status of a check, or the overall status of a run.

    Members are declared from best to worst outcome; :meth:`worst` relies on
    this order. Members compare as plain strings, so never use ``max()`` or
    ``<`` on them directly.
    """

    PASSED = "passed"
    """The data satisfied the rule."""

    WARNED = "warned"
    """The data violated a rule with ``WARN`` severity."""

    NOT_RUN = "not_run"
    """The check did not run: the data could not be read, or the runtime failed."""

    FAILED = "failed"
    """The data violated a rule with ``ERROR`` severity."""

    ERROR = "error"
    """The check could not decide, such as on a missing column; or, for a run,
    the data could not be read, the runtime failed, or failing rows were not
    saved."""

    @property
    def is_passing(self) -> bool:
        """True for statuses that do not fail a run: passed and warned."""
        match self:
            case Status.PASSED | Status.WARNED:
                return True
            case Status.NOT_RUN | Status.FAILED | Status.ERROR:
                return False
            case _:
                assert_never(self)

    @classmethod
    def worst(cls, statuses: Iterable[Status]) -> Status:
        """Returns the worst of ``statuses``, by declaration order.

        Args:
            statuses: The statuses to compare.

        Returns:
            The worst status, or ``PASSED`` if ``statuses`` is empty.
        """
        order = list(cls)
        return max(statuses, key=order.index, default=cls.PASSED)


class Unit(StrEnum):
    """What kind of quantity a check observed, so reports can show it."""

    SHARE = "share"
    """A fraction of values or rows, from 0 to 1; reports show a percentage."""

    COUNT = "count"
    """A number of values or rows."""


@dataclass(frozen=True, slots=True)
class Requirement:
    """The range a check's observed value had to be in to pass.

    Both ends are inclusive, and either may be open. Equal ends require
    exactly that value.

    Attributes:
        minimum: The least passing value, or None for no lower end.
        maximum: The greatest passing value, or None for no upper end.
    """

    minimum: Scalar = None
    maximum: Scalar = None

    def __post_init__(self) -> None:
        """Validates the ends.

        Raises:
            ValueError: If both ends are None, an end is NaN, or the minimum
                is greater than the maximum.
            TypeError: If the ends cannot be compared with each other.
        """
        if self.minimum is None and self.maximum is None:
            raise ValueError("a requirement needs a minimum, a maximum, or both")
        if _is_nan(self.minimum) or _is_nan(self.maximum):
            raise ValueError("a requirement's ends must not be NaN")
        low: Any = self.minimum
        if low is not None and self.maximum is not None and low > self.maximum:
            raise ValueError(
                f"a requirement's minimum {self.minimum!r} is greater than its "
                f"maximum {self.maximum!r}"
            )

    def admits(self, value: Scalar) -> bool:
        """Reports whether ``value`` is in the range. None never is.

        Args:
            value: The value to test.

        Returns:
            True if the value is at least the minimum and at most the maximum.

        Raises:
            TypeError: If the value cannot be compared with an end.
        """
        if value is None:
            return False
        candidate: Any = value
        above = self.minimum is None or candidate >= self.minimum
        below = self.maximum is None or candidate <= self.maximum
        return bool(above and below)

    def to_dict(self) -> dict[str, Any]:
        """Returns the requirement as a JSON-compatible dictionary.

        Each end is encoded as ``CheckResult.to_dict()`` encodes values, next
        to the name of its type.
        """
        return {
            "minimum": _text(self.minimum),
            "minimum_type": _type_of(self.minimum),
            "maximum": _text(self.maximum),
            "maximum_type": _type_of(self.maximum),
        }


@dataclass(frozen=True, slots=True)
class CheckResult:
    """The result of one check.

    Attributes:
        check_id: Stable identifier of the check within its suite.
        rule_type: The type of rule that produced the check, for example
            ``"not_null"``.
        description: What the check means, as reports show it: the suite
            author's description, or else the rule's own statement.
        columns: The columns the check measures, in order of appearance;
            not those only its ``where=`` condition reads.
        severity: The rule's severity.
        status: The outcome of the check.
        statement: The rule's own statement, generated from its
            parameters, such as a pattern. Defaults to ``description``.
        observed: The value the check observed, if any.
        unit: What kind of quantity ``observed`` is, if the rule says.
        required: The range ``observed`` had to be in to pass, if the rule
            decided by one.
        applies_to: How many rows the check applies to: those its
            ``where=`` selects, or every row read. None for a check that
            errored or did not run.
        passing: How many of them passed, for a check that judges rows one
            by one; otherwise None.
        failing: How many of them failed, likewise.
        skipped: How many of them the check skipped because a value it
            needs is missing; they neither passed nor failed. Likewise.
        invalid: How many of them were invalid for the check: one of its
            expressions, or its ``where=``, failed on the row, such as an
            ``add`` that overflowed. They did not pass, and count against
            what the check requires. For every check that decided, 0 unless
            given; None for one that did not, whatever was given.
            ``passing + failing + skipped + invalid`` is ``applies_to``.
        missing_columns: The columns that were missing in the skipped rows.
        invalid_columns: The columns whose values were invalid in the
            invalid rows; empty when an expression failed instead.
        message: Additional detail about the outcome.
        error: Why the check could not decide, stopped at ``compute`` or
            ``decide``. Set if and only if ``status`` is ``ERROR``.
        definition: Required immutable declaration metadata, even if the check
            did not run. Manually constructed results must also supply it.
    """

    check_id: str
    rule_type: str
    description: str
    columns: tuple[str, ...]
    severity: Severity
    status: Status
    statement: str = ""
    observed: Scalar = None
    unit: Unit | None = None
    required: Requirement | None = None
    applies_to: int | None = None
    passing: int | None = None
    failing: int | None = None
    skipped: int | None = None
    invalid: int | None = None
    missing_columns: tuple[str, ...] = ()
    invalid_columns: tuple[str, ...] = ()
    message: str | None = None
    error: ErrorInfo | None = None
    definition: CheckDefinition = field(kw_only=True)

    def __post_init__(self) -> None:
        """Fills in the statement and ``invalid``, and validates the rest.

        Raises:
            ValueError: If ``definition`` is not a ``CheckDefinition`` or its
                rule type differs;
                if ``error`` is set without an ``ERROR`` status, or
                missing with one, or stopped at a step a check has not;
                ``applies_to`` is missing for a check that decided, or it or
                ``invalid`` is set for one that did not; ``invalid`` is
                negative or more than ``applies_to``; ``invalid_columns`` is
                given without invalid rows; or ``passing``, ``failing`` and
                ``skipped`` are not given together, are negative, or do not
                add up, with ``invalid``, to ``applies_to``.
        """
        if not isinstance(self.definition, CheckDefinition):
            raise ValueError("every check needs a recorded definition")
        if self.definition.rule_type != self.rule_type:
            raise ValueError("definition rule type does not match the check")
        if not self.statement:
            object.__setattr__(self, "statement", self.description)
        if (self.status is Status.ERROR) != (self.error is not None):
            raise ValueError("error must be set if and only if status is ERROR")
        if self.error is not None and self.error.step not in _CHECK_STEPS:
            raise ValueError("a check's error stops at compute or decide")
        decided = self.status not in (Status.ERROR, Status.NOT_RUN)
        if decided != (self.applies_to is not None):
            raise ValueError("applies_to is set if and only if the check decided")
        if decided and self.invalid is None:
            object.__setattr__(self, "invalid", 0)
        if not decided and self.invalid:
            raise ValueError("invalid is set only for a check that decided")
        if not decided:
            object.__setattr__(self, "invalid", None)
        if self.invalid is not None and not 0 <= self.invalid <= (self.applies_to or 0):
            raise ValueError("invalid must be from 0 to applies_to")
        if self.invalid_columns and not self.invalid:
            raise ValueError("invalid_columns names the columns of invalid rows")
        counts = [self.passing, self.failing, self.skipped]
        given = [count for count in counts if count is not None]
        if not given:
            return
        if len(given) < len(counts):
            raise ValueError("passing, failing and skipped are given together")
        if any(count < 0 for count in given):
            raise ValueError("passing, failing and skipped must not be negative")
        if sum(given) + (self.invalid or 0) != self.applies_to:
            raise ValueError(
                "passing, failing, skipped and invalid must add up to applies_to"
            )

    @property
    def check_version(self) -> str:
        """The full hash of the required recorded definition."""
        return self.definition.check_version

    def to_dict(self) -> dict[str, Any]:
        """Returns the result as a JSON-compatible dictionary.

        Observed and required values are exact text, or None. Their type
        fields say how to decode them:
        ``"decimal"``, ``"date"``, ``"datetime"``, ``"time"``, ``"duration"``,
        and the ``"NaN"`` and infinities of a ``"float"``. The other types are
        ``"boolean"``, ``"integer"``, and ``"string"``.

        ``unit`` is ``"share"``, ``"count"``, or None. ``required_minimum``
        and ``required_maximum`` are the inclusive range's ends, with their
        types; all four fields are None when no range was required.

        ``applies_to``, ``passing``, ``failing``, ``skipped`` and
        ``invalid`` are the rows the check applies to, and how many of them
        passed, failed, were skipped for a missing value, and were invalid;
        each is None where the check has no such count. ``missing_columns``
        are the columns that were missing in the skipped rows, and
        ``invalid_columns`` those whose values were invalid in the invalid
        rows. ``error`` is as :meth:`ErrorInfo.to_dict`, or None.
        """
        required = (
            self.required.to_dict()
            if self.required
            else {
                "minimum": None,
                "minimum_type": None,
                "maximum": None,
                "maximum_type": None,
            }
        )
        return {
            "check_id": self.check_id,
            "check_version": self.check_version,
            "rule_type": self.rule_type,
            "description": self.description,
            "statement": self.statement,
            "columns": list(self.columns),
            "severity": self.severity.value,
            "status": self.status.value,
            "observed": _text(self.observed),
            "observed_type": _type_of(self.observed),
            "unit": self.unit.value if self.unit is not None else None,
            **{f"required_{key}": value for key, value in required.items()},
            "applies_to": self.applies_to,
            "passing": self.passing,
            "failing": self.failing,
            "skipped": self.skipped,
            "invalid": self.invalid,
            "missing_columns": list(self.missing_columns),
            "invalid_columns": list(self.invalid_columns),
            "message": self.message,
            "error": None if self.error is None else self.error.to_dict(),
        }


class SourceKind(StrEnum):
    """The kind of source a run read, independently of its connector."""

    FILE = "file"
    TABLE = "table"
    DATAFRAME = "dataframe"
    IN_MEMORY = "in_memory"
    UNKNOWN = "unknown"


class FingerprintKind(StrEnum):
    """How a source identifies the bytes, metadata or table version read."""

    SHA256 = "sha256"
    ETAG = "etag"
    ICEBERG_SNAPSHOT = "iceberg_snapshot"
    DELTA_VERSION = "delta_version"
    SPARK_ROWS_V1 = "spark_rows_v1"


class FingerprintCovers(StrEnum):
    """What a fingerprint identifies; different scopes are not comparable."""

    FILE = "file"
    FILES = "files"
    TABLE = "table"
    TABLE_METADATA = "table_metadata"
    ROWS_READ = "rows_read"


class Consistency(StrEnum):
    """How a read is held, not a ranking of its source's guarantees.

    Copies and checkpoints retain the upstream source's acquisition limits.
    A row-count check cannot detect a same-count replacement. Shared memory
    requires the caller not to mutate its data during a run.
    """

    COPY = "copy"
    ROW_COUNT_CHECKED = "row_count_checked"
    TIME_TRAVEL = "time_travel"
    TRANSACTION = "transaction"
    TABLE_VERSION = "table_version"
    WORKING_COPY = "working_copy"
    CHECKPOINT = "checkpoint"
    SHARED_MEMORY = "shared_memory"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """The source a run read: what it is, where it came from, and when.

    Attributes:
        name: Where the data was read from, such as a path, a URL, a table,
            or ``"in-memory DataFrame"``.
        taken_at: When acquisition completed. Must be timezone-aware.
        modified_at: When the source says the data last changed, or None if
            it does not say. Must be timezone-aware.
        details: Source-specific interpretation details, such as an archive
            member or text encoding. Copied into an immutable mapping.
        kind: The kind of source, or unknown for an unspecified source.
        data_as_of: The effective data time, or the observed completion of
            copying, pinning, checkpointing or conversion. None if the source
            cannot establish it, as with SQL Server's snapshot boundary.
            Must be timezone-aware; does not date when values originated.
        fingerprint_kind: The kind of fingerprint, or None if unavailable.
        fingerprint: The full digest or opaque version token. A SHA-256 is
            64 lowercase hexadecimal characters. Other tokens retain case.
        fingerprint_covers: What the fingerprint covers. All three
            fingerprint fields are supplied together, or all are None.
            Compare them alongside source identity and interpretation details.
            Compatible Spark row fingerprints can compare content across applications.
        consistency: The mechanism holding the read, or unknown. Does not
            promise stronger acquisition guarantees than the source provides.
        engine_version: The engine's reported version, or None if unavailable.
            A client-library version is not an engine version.
    """

    name: str
    taken_at: datetime
    modified_at: datetime | None = None
    details: Mapping[str, str] = field(default_factory=dict)
    kind: SourceKind = SourceKind.UNKNOWN
    data_as_of: datetime | None = None
    fingerprint_kind: FingerprintKind | None = None
    fingerprint: str | None = None
    fingerprint_covers: FingerprintCovers | None = None
    consistency: Consistency = Consistency.UNKNOWN
    engine_version: str | None = None

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the source or a detail key is empty, a timestamp
                is naive, an enum value is unknown, a fingerprint is incomplete
                or malformed, or the engine version is empty.
            TypeError: If a fingerprint, engine version, or detail key or
                value is not a string.
        """
        if not self.name:
            raise ValueError("a source's name must be a non-empty string")
        _require_aware("taken_at", self.taken_at)
        if self.modified_at is not None:
            _require_aware("modified_at", self.modified_at)
        if self.data_as_of is not None:
            _require_aware("data_as_of", self.data_as_of)
        object.__setattr__(self, "kind", SourceKind(self.kind))
        object.__setattr__(self, "consistency", Consistency(self.consistency))
        if self.fingerprint_kind is not None:
            object.__setattr__(
                self, "fingerprint_kind", FingerprintKind(self.fingerprint_kind)
            )
        if self.fingerprint_covers is not None:
            object.__setattr__(
                self, "fingerprint_covers", FingerprintCovers(self.fingerprint_covers)
            )
        supplied = [
            self.fingerprint_kind is not None,
            self.fingerprint is not None,
            self.fingerprint_covers is not None,
        ]
        if any(supplied) and not all(supplied):
            raise ValueError(
                "fingerprint kind, value and coverage must be given together"
            )
        for name in ("fingerprint", "engine_version"):
            value = getattr(self, name)
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError(f"{name} must be a string")
                if not value:
                    raise ValueError(f"{name} must not be empty")
        if (self.fingerprint_kind is FingerprintKind.SPARK_ROWS_V1) != (
            self.fingerprint_covers is FingerprintCovers.ROWS_READ
        ):
            raise ValueError("spark_rows_v1 fingerprints must cover rows_read")
        if self.fingerprint_kind in (
            FingerprintKind.SHA256,
            FingerprintKind.SPARK_ROWS_V1,
        ) and not re.fullmatch("[0-9a-f]{64}", self.fingerprint or ""):
            raise ValueError(
                f"{self.fingerprint_kind} must be 64 lowercase hexadecimal characters"
            )
        for key, value in self.details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("source details must map strings to strings")
            if not key:
                raise ValueError("source detail keys must not be empty")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def to_dict(self) -> dict[str, Any]:
        """Returns the source as a JSON-compatible dictionary."""
        modified_at = self.modified_at
        record: dict[str, Any] = {
            "source": self.name,
            "source_kind": self.kind.value,
            "taken_at": self.taken_at.isoformat(),
            "data_as_of": self.data_as_of.isoformat() if self.data_as_of else None,
            "modified_at": modified_at.isoformat() if modified_at is not None else None,
            "fingerprint_kind": (
                self.fingerprint_kind.value if self.fingerprint_kind else None
            ),
            "fingerprint": self.fingerprint,
            "fingerprint_covers": (
                self.fingerprint_covers.value if self.fingerprint_covers else None
            ),
            "consistency": self.consistency.value,
            "engine_version": self.engine_version,
        }
        if self.details:
            record["details"] = dict(self.details)
        return record


@dataclass(frozen=True, slots=True)
class Found:
    """One thing a run found when it looked for a delivery, such as a file.

    Attributes:
        location: Where it is: a path, a URL without its query, or a table.
        size: Its size in bytes, or None if the place does not say.
        modified_at: When the place says it was last written, or None if it
            does not say. Must be timezone-aware.
    """

    location: str
    size: int | None = None
    modified_at: datetime | None = None

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the location is empty, the size negative, or the
                time naive.
        """
        if not self.location:
            raise ValueError("a found location must not be empty")
        if self.size is not None and self.size < 0:
            raise ValueError("a found size must not be negative")
        if self.modified_at is not None:
            _require_aware("modified_at", self.modified_at)

    def to_dict(self) -> dict[str, Any]:
        """Returns what was found as a JSON-compatible dictionary."""
        modified_at = self.modified_at
        return {
            "location": self.location,
            "size": self.size,
            "modified_at": None if modified_at is None else modified_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class Column:
    """A column's name and type, as a schema in a record holds it.

    Attributes:
        name: The column's name.
        type: Its type as text, such as ``"int64"`` or ``"timestamp[us, tz=UTC]"``.
    """

    name: str
    type: str

    def to_dict(self) -> dict[str, str]:
        """Returns the column as a JSON-compatible dictionary."""
        return {"name": self.name, "type": self.type}


@dataclass(frozen=True, slots=True)
class Expectation:
    """The outcome of one thing a delivery is expected to be.

    Attributes:
        status: ``PASSED`` or ``FAILED`` once decided; ``NOT_RUN`` if it was
            not decided, because an earlier expectation failed or the run
            stopped before it.
        message: What was found, in words, or why it was not decided; None
            when there is nothing to add.
        reason: Why it failed, as a code from :mod:`quollara.core.reasons`,
            such as ``"file_missing"``; given exactly when it failed.
        details: Facts about why it failed, under the keys the code's
            catalogue entry lists; empty unless it failed.
    """

    status: Status
    message: str | None = None
    reason: str | None = None
    details: Mapping[str, Detail] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the status, and that a failure says why.

        Raises:
            ValueError: If the status is ``WARNED`` or ``ERROR``, which a
                delivery's expectations never have; or a reason is given for
                an outcome that did not fail, or missing for one that did, or
                is not written as a code; or details are given without a
                failure.
        """
        object.__setattr__(self, "status", Status(self.status))
        if self.status not in (Status.PASSED, Status.FAILED, Status.NOT_RUN):
            raise ValueError("an expectation is passed, failed or not run")
        failed = self.status is Status.FAILED
        if failed != (self.reason is not None):
            raise ValueError("an expectation that failed says why, as a reason code")
        if self.reason is not None:
            check_code(self.reason)
        if self.details and not failed:
            raise ValueError("an expectation has details only when it failed")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def to_dict(self) -> dict[str, Any]:
        """Returns the outcome as a JSON-compatible dictionary."""
        return {
            "status": self.status.value,
            "reason": self.reason,
            "message": self.message,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class SchemaResult:
    """The outcome of a delivery's expected schema.

    Attributes:
        outcome: Whether the delivery's columns are as agreed.
        columns: The agreed columns, in order.
        order: ``"exact"`` if their order is agreed, ``"any"`` if not.
        extra: ``"fail"`` if other columns fail the schema, ``"allow"`` if not.
        differences: Every difference found, in words, such as
            ``"missing column currency"``; empty unless it failed.
    """

    outcome: Expectation
    columns: tuple[Column, ...]
    order: Literal["exact", "any"] = "exact"
    extra: Literal["fail", "allow"] = "fail"
    differences: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If ``order`` or ``extra`` is unknown, or differences
                are given for a schema that did not fail, or none for one
                that did.
        """
        if self.order not in ("exact", "any"):
            raise ValueError("order is 'exact' or 'any'")
        if self.extra not in ("fail", "allow"):
            raise ValueError("extra is 'fail' or 'allow'")
        object.__setattr__(self, "columns", tuple(self.columns))
        object.__setattr__(self, "differences", tuple(self.differences))
        if (self.outcome.status is Status.FAILED) != bool(self.differences):
            raise ValueError("a failed schema has its differences, and only it")

    def to_dict(self) -> dict[str, Any]:
        """Returns the outcome as a JSON-compatible dictionary."""
        return {
            **self.outcome.to_dict(),
            "order": self.order,
            "extra": self.extra,
            "columns": [column.to_dict() for column in self.columns],
            "differences": list(self.differences),
        }


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """What a run found about the delivery it checked, before any row check.

    A delivery is decided in order: is it there, can it be read, are its
    columns as agreed, does it hold enough rows. Once one fails, the later
    ones are ``NOT_RUN``, and so is every row check.

    Attributes:
        adapter: How the delivery was looked for, such as
            ``"file_partition"``.
        adapter_version: The version of that adapter's meaning.
        version: The full hash of the declaration: the adapter and its
            version, the expected schema, and ``min_rows``, without the
            values of this run, such as the day.
        statement: What the delivery is expected to be, in words, such as
            ``"holdings has files for file_date 2026-11-12"``.
        parameters: The values this run looked for, by name, such as
            ``{"file_date": date(2026, 11, 12)}``.
        looked_at: When the run looked. Must be timezone-aware.
        availability: Whether the delivery is there.
        found: What was found, such as each file; empty for a table.
        readable: Whether the delivery could be read.
        expected_schema: Whether its columns are as agreed; None if no
            schema was agreed.
        observed_schema: The columns read, in order, as the checks see them;
            None if nothing was read.
        min_rows: The fewest rows the delivery must hold.
        rows: Whether it holds that many.
        observed_rows: How many rows it holds; None if not counted.
    """

    adapter: str
    adapter_version: str
    version: str
    statement: str
    parameters: Mapping[str, Scalar]
    looked_at: datetime
    availability: Expectation
    readable: Expectation
    rows: Expectation
    min_rows: int
    found: tuple[Found, ...] = ()
    expected_schema: SchemaResult | None = None
    observed_schema: tuple[Column, ...] | None = None
    observed_rows: int | None = None

    def __post_init__(self) -> None:
        """Validates the fields, and that they were decided in order.

        Raises:
            ValueError: If a text field is empty, the time is naive,
                ``min_rows`` or the observed rows are negative, an
                expectation passed or failed after one that did not pass, or
                the rows' outcome disagrees with the counts.
            TypeError: If a parameter's name is not text or its value not a
                scalar.
        """
        for name in ("adapter", "adapter_version", "version", "statement"):
            if not getattr(self, name):
                raise ValueError(f"a delivery's {name} must not be empty")
        _require_aware("looked_at", self.looked_at)
        if self.min_rows < 0:
            raise ValueError("min_rows must not be negative")
        if self.observed_rows is not None and self.observed_rows < 0:
            raise ValueError("observed rows must not be negative")
        for name, value in self.parameters.items():
            if type(name) is not str or not name:
                raise TypeError("a delivery's parameters are named by text")
            if not isinstance(value, _SCALARS):
                raise TypeError("a delivery's parameters must be scalars")
        object.__setattr__(self, "parameters", MappingProxyType(dict(self.parameters)))
        object.__setattr__(self, "found", tuple(self.found))
        if self.observed_schema is not None:
            object.__setattr__(self, "observed_schema", tuple(self.observed_schema))
        previous = Status.PASSED
        for outcome in self.expectations:
            if outcome.status is not Status.NOT_RUN and previous is not Status.PASSED:
                raise ValueError("a delivery is decided in order: there, readable, ...")
            previous = outcome.status
        passed = self.rows.status is Status.PASSED
        if self.rows.status is not Status.NOT_RUN and (
            self.observed_rows is None
            or (self.observed_rows >= self.min_rows) != passed
        ):
            raise ValueError("the rows' outcome must follow from the counts")

    @property
    def expectations(self) -> tuple[Expectation, ...]:
        """Each expectation's outcome, in the order they are decided."""
        schema = () if self.expected_schema is None else (self.expected_schema.outcome,)
        return (self.availability, self.readable, *schema, self.rows)

    @property
    def status(self) -> Status:
        """``FAILED`` if one failed, ``PASSED`` if all passed, else ``NOT_RUN``."""
        return Status.worst(outcome.status for outcome in self.expectations)

    @property
    def problem(self) -> str | None:
        """Why the delivery is not as expected, in a few words; None if it is.

        Such as ``"the delivery is not there"``, for reports and for row
        checks that did not run.
        """
        reasons = ["is not there", "cannot be read"]
        if self.expected_schema is not None:
            reasons.append("is not as agreed")
        reasons.append(f"has fewer than {_rows(self.min_rows)}")
        for outcome, reason in zip(self.expectations, reasons, strict=True):
            if outcome.status is Status.FAILED:
                return f"the delivery {reason}"
        return None

    def to_dict(self) -> dict[str, Any]:
        """Returns the delivery as a JSON-compatible dictionary.

        Parameters are exact text, with their types beside them, as a run's
        ``slice`` is.
        """
        observed = self.observed_schema
        return {
            "status": self.status.value,
            "version": self.version,
            "looked_at": self.looked_at.isoformat(),
            "availability": {
                "adapter": self.adapter,
                "adapter_version": self.adapter_version,
                "statement": self.statement,
                "parameters": {
                    name: _text(value) for name, value in self.parameters.items()
                },
                "parameter_types": {
                    name: _type_of(value) for name, value in self.parameters.items()
                },
                **self.availability.to_dict(),
                "found": [item.to_dict() for item in self.found],
            },
            "readable": self.readable.to_dict(),
            "expected_schema": None
            if self.expected_schema is None
            else self.expected_schema.to_dict(),
            "observed_schema": None
            if observed is None
            else [column.to_dict() for column in observed],
            "rows": {
                **self.rows.to_dict(),
                "min_rows": self.min_rows,
                "observed": self.observed_rows,
            },
        }


def _rows(count: int) -> str:
    return "1 row" if count == 1 else f"{count} rows"


class Step(StrEnum):
    """Where a run, or one check, stopped.

    A run stops at ``read``, ``compute``, ``load_failing_rows`` or
    ``clean_up``, which says what it kept. A check stops at ``compute`` or
    ``decide``.
    """

    READ = "read"
    """Reading the data. No check ran."""

    COMPUTE = "compute"
    """Computing and deciding the checks: no check ran. For one check,
    computing its values: they could not be computed."""

    DECIDE = "decide"
    """For one check only: its rule deciding from its values. It could not
    decide."""

    LOAD_FAILING_ROWS = "load_failing_rows"
    """Loading the failing rows asked for. The checks' results are kept."""

    CLEAN_UP = "clean_up"
    """Cleaning up after the checks. Their results are kept."""

    @property
    def checks_ran(self) -> bool:
        """True if the checks had been decided when a run stopped here."""
        return self in (Step.LOAD_FAILING_ROWS, Step.CLEAN_UP)


_CHECK_STEPS = (Step.COMPUTE, Step.DECIDE)


@dataclass(frozen=True, slots=True)
class EngineJob:
    """One piece of work an engine ran for a run, by the engine's own ID.

    Attributes:
        step: The part of the run it was sent for: ``read``, ``compute``,
            ``load_failing_rows`` or ``clean_up``.
        job_id: The engine's ID for it, such as a BigQuery job ID, a Trino
            query ID or a Spark job ID, as the engine gives it.
    """

    step: Step
    job_id: str

    def __post_init__(self) -> None:
        """Validates the step and the ID.

        Raises:
            ValueError: If the step is ``decide``, which belongs to one check,
                or the ID is empty.
            TypeError: If the ID is not text.
        """
        if self.step is Step.DECIDE:
            raise ValueError("an engine's work is sent by the run, never at decide")
        if not isinstance(self.job_id, str):
            raise TypeError("an engine's job ID must be text")
        if not self.job_id:
            raise ValueError("an engine's job ID must not be empty")

    def to_dict(self) -> dict[str, Any]:
        """Returns the job as a JSON-compatible dictionary."""
        return {"step": self.step.value, "job_id": self.job_id}


@dataclass(frozen=True, slots=True)
class ErrorInfo:
    """What went wrong in a run, or in one check, in fields a program can act on.

    It is plain data, not an exception: a run records it and never raises.

    Attributes:
        step: Where the run, or the check, stopped.
        type: What went wrong.
        raised_by: Which part reported it: the dataset's or the runtime's
            class, as the suite's author wrote it, such as ``"File"`` or
            ``"BigQueryRuntime"``; for a check that could not decide, its
            rule's class.
        message: What failed, why, what helps, and, for a run, what was
            kept, in Quollara's words. Other errors' messages can quote the
            data, so they are left out, and logged by the ``quollara``
            logger.
        cause: The original error's class, such as ``"ConnectionError"``;
            None if Quollara found the problem itself.
        engine_code: The engine's own code for the error, or None.
        details: Facts about this error, such as a job ID. Copied into an
            immutable mapping.
    """

    step: Step
    type: ErrorType
    raised_by: str
    message: str
    cause: str | None = None
    engine_code: str | None = None
    details: Mapping[str, Detail] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Copies ``details`` into an immutable mapping."""
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def to_dict(self) -> dict[str, Any]:
        """Returns the error as a JSON-compatible dictionary."""
        return {
            "step": self.step.value,
            "type": self.type.value,
            "raised_by": self.raised_by,
            "cause": self.cause,
            "engine_code": self.engine_code,
            "message": self.message,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class RunResult:
    """The result of running a suite against a dataset.

    Attributes:
        run_id: Unique identifier of this run.
        suite: Name of the suite that ran.
        dataset: Name of the dataset that was checked.
        runtime: Name of the runtime that computed the metrics.
        quollara_version: Version of Quollara that produced the result.
        started_at: When the run started. Must be timezone-aware.
        finished_at: When the run finished, including requested failing-row
            transfers. Must be timezone-aware.
        row_count: Number of rows read: the dataset's, or those ``where``
            selects. ``None`` if the data could not be read.
        checks: The result of every check in the suite, in suite order.
        source: The source the run read: what it is, where it came from,
            and when; None if it could not be read.
        error: Why the run could not complete, or None. If it stopped while
            reading or computing, no check ran; after that, every check
            keeps its result.
        warnings: Problems that did not change how the run ended, in the
            order they happened: first each column with invalid values, in
            the data's order, with the column and the counts in
            ``details``; then any failure after the run's error.
        where: The suite's ``where=`` condition in words, such as
            ``"day is 2026-10-27"``, or None if the run checked every row.
        slice: The part of the data the run checked, as column values, such
            as ``{"day": date(2026, 10, 27)}``: read from the suite's
            ``where=`` when it is equalities of columns to values, joined
            with ``&``. ``{}`` for a run of every row; None for a ``where=``
            that is not values, such as a range. Kept when the read fails.
        labels: Text the caller gave the run, by name, such as
            ``{"pipeline": "daily_orders"}``, sorted by name; ``{}`` if none.
        engine_jobs: The work the engine ran for the run, in the order it
            was sent, by the engine's own IDs, including the work of a read
            that failed. Empty for a runtime whose engine gives no IDs.
        delivery: What the run found about the delivery, for a suite with
            a ``delivery=``; None otherwise. A delivery that is not as
            expected fails the run, and no check runs.
        suite_version: The full hash of check IDs and versions, including for
            empty suites. Check order and suite where do not affect it.
        check_definitions: Unique immutable definitions, sorted by full version.
    """

    run_id: str
    suite: str
    dataset: str
    runtime: str
    quollara_version: str
    started_at: datetime
    finished_at: datetime
    row_count: int | None
    checks: tuple[CheckResult, ...]
    source: SourceInfo | None = None
    error: ErrorInfo | None = None
    warnings: tuple[ErrorInfo, ...] = ()
    where: str | None = None
    slice: Mapping[str, Scalar] | None = None
    labels: Mapping[str, str] = field(default_factory=dict)
    engine_jobs: tuple[EngineJob, ...] = ()
    delivery: DeliveryResult | None = None

    @property
    def suite_version(self) -> str:
        """Identifies the collection of checks, independently of data selection."""
        return suite_version(
            (check.check_id, check.check_version) for check in self.checks
        )

    @property
    def check_definitions(self) -> tuple[CheckDefinition, ...]:
        """Returns each known definition once, sorted by its full version."""
        known = {
            check.definition.check_version: check.definition for check in self.checks
        }
        return tuple(known[key] for key in sorted(known))

    def __post_init__(self) -> None:
        """Validates the timestamps, and that nothing went undone unexplained.

        Raises:
            ValueError: If a timestamp is naive, or the run finished before it
                started; its error or a warning stopped at ``decide``, where
                only a check stops; a check did not run although the run
                did not stop before the checks, or one ran although it did
                (no check runs on a delivery that failed, and every check
                runs on one that passed); or the slice does not fit
                ``where``: values without it, or ``{}`` with it; or a
                label's name is empty.
            TypeError: If a slice's column is not text or a value not a
                scalar, a label's name or value is not text, or an engine
                job is not an ``EngineJob``.
        """
        _require_aware("started_at", self.started_at)
        _require_aware("finished_at", self.finished_at)
        if self.finished_at < self.started_at:
            raise ValueError("finished_at must not be earlier than started_at")
        for problem in (self.error, *self.warnings):
            if problem is not None and problem.step is Step.DECIDE:
                raise ValueError("only a check stops at decide")
        not_run = [check.status is Status.NOT_RUN for check in self.checks]
        delivery = self.delivery
        if delivery is not None and delivery.status is Status.FAILED:
            if not all(not_run):
                raise ValueError("a check ran on a delivery that failed")
        elif self.error is None or self.error.step.checks_ran:
            if any(not_run):
                raise ValueError("a check did not run, but the run did not stop")
            if delivery is not None and delivery.status is not Status.PASSED:
                raise ValueError("the checks ran on a delivery that was not decided")
        elif not all(not_run):
            raise ValueError("the run stopped before its checks, but a check ran")
        if self.where is None and self.slice:
            raise ValueError("a run of every row has the slice {}")
        if self.where is not None and self.slice == {}:
            raise ValueError("a run of some rows has a slice of values, or None")
        if self.where is None or self.slice is not None:
            for column, value in (self.slice or {}).items():
                if type(column) is not str or not column:
                    raise TypeError("a slice's columns must be non-empty text")
                if not isinstance(value, _SCALARS):
                    raise TypeError("a slice's values must be scalars")
            object.__setattr__(self, "slice", MappingProxyType(dict(self.slice or {})))
        labels = checked_labels(self.labels)
        object.__setattr__(self, "labels", MappingProxyType(dict(sorted(labels))))
        jobs = tuple(self.engine_jobs)
        if not all(isinstance(job, EngineJob) for job in jobs):
            raise TypeError("engine_jobs must hold EngineJob values")
        object.__setattr__(self, "engine_jobs", jobs)

    @property
    def passed(self) -> bool:
        """True unless a check or run operation failed; warnings still pass."""
        return self.status.is_passing

    @property
    def status(self) -> Status:
        """The run's status, ranked ERROR > FAILED > NOT_RUN > WARNED > PASSED.

        An error makes the run ERROR whatever its checks' statuses; warnings
        do not. Otherwise this is the worst status of its checks and its
        delivery; a run with no checks has passed.
        """
        if self.error is not None:
            return Status.ERROR
        statuses = [check.status for check in self.checks]
        if self.delivery is not None:
            statuses.append(self.delivery.status)
        return Status.worst(statuses)

    @property
    def duration(self) -> timedelta:
        """How long the run took, including requested failing-row transfers."""
        return self.finished_at - self.started_at

    @property
    def status_counts(self) -> Mapping[Status, int]:
        """The number of checks with each status, including zero counts."""
        counts = dict.fromkeys(Status, 0)
        for check in self.checks:
            counts[check.status] += 1
        return counts

    def check(self, check: str | HasCheckId) -> CheckResult:
        """Returns the result of one check.

        Example::

            result.check("not_null:order_id").status
            result.check(sku_rule).observed

        Args:
            check: A check ID, such as ``"not_null:order_id"`` or the
                ``name=`` given to the check, or the rule object itself.

        Returns:
            The check's result.

        Raises:
            KeyError: If no check in this run has that ID. The message lists
                the IDs that exist.
        """
        check_id = check if isinstance(check, str) else check.check_id
        for result in self.checks:
            if result.check_id == check_id:
                return result
        available = ", ".join(repr(result.check_id) for result in self.checks)
        raise KeyError(f"no check {check_id!r} in this run; checks: {available}")

    def raise_for_failures(self) -> None:
        """Raises if a check or run operation failed. Warnings do not raise.

        Raises:
            ChecksFailedError: If the run did not pass. The message names each
                check that did not pass and its status, then the run's error.
        """
        if self.passed:
            return
        not_passing = [c for c in self.checks if not c.status.is_passing]
        details = ", ".join(f"{c.check_id} ({c.status.value})" for c in not_passing)
        reasons = []
        if self.delivery is not None and (problem := self.delivery.problem):
            reasons.append(problem)
        if not_passing:
            reasons.append(
                f"{len(not_passing)} of {len(self.checks)} checks did not pass: "
                f"{details}"
            )
        if self.error is not None:
            reasons.append(self.error.message)
        message = f"suite {self.suite!r} did not pass: {'; '.join(reasons)}"
        raise ChecksFailedError(message, self)

    def to_dict(self) -> dict[str, Any]:
        """Returns the result as a JSON-compatible dictionary.

        One document holds ``schema_version``, ``run``, ``delivery`` (None
        without a ``delivery=``), ``checks``, ``warnings``, ``engine_jobs``
        and ``definitions``: each check's definition once,
        which its ``check_version`` names. Every field is declared by the
        packaged JSON Schema; any change to it, including an added field,
        increments the version.

        Timestamps are ISO-8601 strings with their UTC offset, and enums are
        their string values. Measurements are exact text with types;
        counts stay integers. Checks and warnings carry the run's ID and
        their zero-based position. No data rows are included.
        """
        run = {
            "run_id": self.run_id,
            "suite": self.suite,
            "suite_version": self.suite_version,
            "dataset": self.dataset,
            "where": self.where,
            "labels": dict(self.labels),
            "slice": None
            if self.slice is None
            else {column: _text(value) for column, value in self.slice.items()},
            "slice_types": None
            if self.slice is None
            else {column: _type_of(value) for column, value in self.slice.items()},
            "runtime": self.runtime,
            "quollara_version": self.quollara_version,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "rows_read": self.row_count,
            "status": self.status.value,
            "error": None if self.error is None else self.error.to_dict(),
        }
        source = self.source.to_dict() if self.source is not None else {}
        run.update(
            {
                key: source.get(key)
                for key in (
                    "source",
                    "source_kind",
                    "taken_at",
                    "data_as_of",
                    "modified_at",
                    "fingerprint_kind",
                    "fingerprint",
                    "fingerprint_covers",
                    "consistency",
                    "engine_version",
                )
            }
        )
        run["source_details"] = source.get("details", {})
        return {
            "schema_version": SCHEMA_VERSION,
            "run": run,
            "delivery": None if self.delivery is None else self.delivery.to_dict(),
            "checks": [
                {"run_id": self.run_id, "position": position, **check.to_dict()}
                for position, check in enumerate(self.checks)
            ],
            "warnings": [
                {"run_id": self.run_id, "position": position, **warning.to_dict()}
                for position, warning in enumerate(self.warnings)
            ],
            "engine_jobs": [
                {"run_id": self.run_id, "position": position, **job.to_dict()}
                for position, job in enumerate(self.engine_jobs)
            ],
            "definitions": [
                definition.to_dict() for definition in self.check_definitions
            ],
        }


_SCALARS = (bool, int, float, Decimal, str, date, time, timedelta)


def checked_labels(labels: object) -> list[tuple[str, str]]:
    """Returns a run's labels as name and value pairs, if they are all text.

    A refusal names the label, or the type of a name that is not text, and
    never quotes a value.

    Args:
        labels: What the caller gave as the run's labels.

    Returns:
        Each label's name and value, in the order given.

    Raises:
        TypeError: If ``labels`` is not a mapping, or a name or a value is
            not text.
        ValueError: If a name is empty.
    """
    if not isinstance(labels, Mapping):
        raise TypeError(f"labels must map names to text, got {type(labels).__name__}")
    pairs = []
    for name, value in labels.items():
        if not isinstance(name, str):
            raise TypeError(
                f"labels: a name is of type {type(name).__name__}, not text"
            )
        if not name:
            raise ValueError("labels: a name is empty")
        if not isinstance(value, str):
            raise TypeError(
                f"labels[{name!r}] is of type {type(value).__name__}, not text"
            )
        pairs.append((str(name), str(value)))
    return pairs


def _is_nan(value: Scalar) -> bool:
    match value:
        case float():
            return math.isnan(value)
        case Decimal():
            return value.is_nan()
        case _:
            return False


def _require_aware(label: str, moment: datetime) -> None:
    if moment.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")


def _text(value: Scalar) -> str | None:
    """Encodes a measurement as exact text, independently of its type."""
    match value:
        case None:
            return None
        case bool():
            return "true" if value else "false"
        case float() if math.isnan(value):
            return "NaN"
        case float() if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        case int() | float() | Decimal():
            return str(value)
        case datetime() | date() | time():
            return value.isoformat()
        case timedelta():
            return _iso_duration(value)
        case str():
            return value
        case _:
            assert_never(value)


def _iso_duration(duration: timedelta) -> str:
    microseconds = abs(duration) // timedelta(microseconds=1)
    seconds, fraction = divmod(microseconds, 1_000_000)
    text = f"{seconds}.{fraction:06d}".rstrip("0").rstrip(".")
    return f"{'-' if duration < timedelta(0) else ''}PT{text}S"


type _ScalarType = Literal[
    "boolean",
    "integer",
    "float",
    "decimal",
    "string",
    "date",
    "datetime",
    "time",
    "duration",
]


def _type_of(value: Scalar) -> _ScalarType | None:
    """Names a value's type, so a reader can decode its JSON encoding."""
    match value:
        case None:
            return None
        case bool():
            return "boolean"
        case int():
            return "integer"
        case float():
            return "float"
        case Decimal():
            return "decimal"
        case str():
            return "string"
        # datetime is a subclass of date, so it is matched first.
        case datetime():
            return "datetime"
        case date():
            return "date"
        case time():
            return "time"
        case timedelta():
            return "duration"
        case _:
            assert_never(value)
