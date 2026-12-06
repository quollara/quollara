"""What happened when a suite ran, as plain data that reports render."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, Protocol, assert_never

from quollara.core.definition import CheckDefinition, canonical_json, suite_version
from quollara.core.errors import ChecksFailedError, Detail, ErrorType
from quollara.core.missing import Missing
from quollara.core.reasons import (
    MISMATCHES,
    STOPPED_BY,
    MismatchKind,
    StoppedBy,
    check_code,
)

SCHEMA_VERSION = 1
"""The version of the run record's format, which the packaged schema describes."""

type Scalar = (
    bool | int | float | str | Decimal | date | datetime | time | timedelta | None
)
"""A value a check observed, or an end of the range it required.

``to_dict()`` encodes every such value as valid JSON, next to the name of its
type.
"""


_SHA256 = re.compile("[0-9a-f]{64}")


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
        columns: The columns the check reads: those it measures, in order
            of appearance, then those only its failing-row condition or its
            ``where=`` condition reads.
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
        stopped_by: What stopped a check that did not run: the delivery
            step that failed, such as ``"availability"``, or ``"run"`` when
            the run stopped before its checks. Set if and only if ``status``
            is ``NOT_RUN``.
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
    stopped_by: StoppedBy | None = None
    definition: CheckDefinition = field(kw_only=True)

    def __post_init__(self) -> None:
        """Fills in the statement and ``invalid``, and validates the rest.

        Raises:
            ValueError: If ``definition`` is not a ``CheckDefinition`` or its
                rule type differs;
                if ``error`` is set without an ``ERROR`` status, or
                missing with one, or stopped at a step a check has not;
                ``stopped_by`` is not set exactly for a check that did not
                run, or is unknown;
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
        if (self.status is Status.NOT_RUN) != (self.stopped_by is not None):
            raise ValueError("stopped_by is set if and only if the check did not run")
        if self.stopped_by is not None and self.stopped_by not in STOPPED_BY:
            raise ValueError(f"stopped_by is one of {', '.join(STOPPED_BY)}")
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
        rows. ``error`` is as :meth:`ErrorInfo.to_dict`, or None, and
        ``stopped_by`` says what stopped a check that did not run.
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
            "stopped_by": self.stopped_by,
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


class FingerprintCovers(StrEnum):
    """What a fingerprint identifies; different scopes are not comparable.

    ``file`` is the data read from one file: its bytes, or the selected ZIP
    member's uncompressed bytes. ``files`` is the data read from a folder's
    files, without their names, so the same files sent again under other
    names have the same fingerprint.
    """

    FILE = "file"
    FILES = "files"
    TABLE = "table"
    TABLE_METADATA = "table_metadata"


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

    A delivery's files are looked for before they are read, so a source that
    was looked at but not read, because nothing was there or it could not
    be read, says where the run looked and what it found, and no more.

    Attributes:
        name: Where the data was read from, such as a path, a URL, a table,
            or ``"in-memory DataFrame"``; or where the run looked.
        taken_at: When acquisition completed; None if the source was looked
            at but not read. Must be timezone-aware.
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
        files: The files of a file source, in the order read, each with its
            digest; for a source looked at but not read, those found, without
            one. Empty for a table.
        columns: The columns read, in order, as the checks see them; empty
            if nothing was read.
    """

    name: str
    taken_at: datetime | None = None
    modified_at: datetime | None = None
    details: Mapping[str, str] = field(default_factory=dict)
    kind: SourceKind = SourceKind.UNKNOWN
    data_as_of: datetime | None = None
    fingerprint_kind: FingerprintKind | None = None
    fingerprint: str | None = None
    fingerprint_covers: FingerprintCovers | None = None
    consistency: Consistency = Consistency.UNKNOWN
    engine_version: str | None = None
    files: tuple[SourceFile, ...] = ()
    columns: tuple[Column, ...] = ()

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the source or a detail key is empty, a timestamp
                is naive, an enum value is unknown, a fingerprint is incomplete
                or malformed, or the engine version is empty; a source not
                read has more than its name, kind and files, or a digest; a
                file is listed twice; or the columns are not numbered in
                order or repeat a name.
            TypeError: If a fingerprint, engine version, or detail key or
                value is not a string, or a file not a :class:`SourceFile`.
        """
        if not self.name:
            raise ValueError("a source's name must be a non-empty string")
        files = tuple(self.files)
        if not all(isinstance(item, SourceFile) for item in files):
            raise TypeError("a source's files are SourceFile values")
        if len({item.location for item in files}) != len(files):
            raise ValueError("a source lists each file once")
        object.__setattr__(self, "files", files)
        object.__setattr__(
            self, "columns", _numbered(self.columns, "a source's columns")
        )
        if self.taken_at is None:
            read = (
                self.modified_at,
                self.data_as_of,
                self.fingerprint,
                self.fingerprint_kind,
                self.fingerprint_covers,
                self.engine_version,
            )
            if (
                any(value is not None for value in read)
                or self.details
                or self.columns
                or Consistency(self.consistency) is not Consistency.UNKNOWN
                or any(item.sha256 is not None for item in files)
            ):
                raise ValueError(
                    "a source that was not read has only its name, kind and files"
                )
        else:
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
        if self.fingerprint_kind is FingerprintKind.SHA256 and not re.fullmatch(
            "[0-9a-f]{64}", self.fingerprint or ""
        ):
            raise ValueError(
                f"{self.fingerprint_kind} must be 64 lowercase hexadecimal characters"
            )
        for key, value in self.details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("source details must map strings to strings")
            if not key:
                raise ValueError("source detail keys must not be empty")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    @property
    def read(self) -> bool:
        """True if the source was read; False if it was only looked at."""
        return self.taken_at is not None

    def to_dict(self) -> dict[str, Any]:
        """Returns the source's own facts as a JSON-compatible dictionary.

        Its files and columns are lists of their own in a record, so they
        are left out.
        """
        return {
            "source_name": self.name,
            "source_kind": self.kind.value,
            "source_taken_at": _instant(self.taken_at),
            "source_data_as_of": _instant(self.data_as_of),
            "source_modified_at": _instant(self.modified_at),
            "source_fingerprint_kind": (
                self.fingerprint_kind.value if self.fingerprint_kind else None
            ),
            "source_fingerprint": self.fingerprint,
            "source_fingerprint_covers": (
                self.fingerprint_covers.value if self.fingerprint_covers else None
            ),
            "source_consistency": self.consistency.value,
            "source_details": dict(self.details),
            "engine_version": self.engine_version,
        }


@dataclass(frozen=True, slots=True)
class SourceFile:
    """One file of a run's source, such as one of a folder's files.

    Attributes:
        location: Where it is: a path, or a URL without its query.
        size: Its size in bytes, or None if the place does not say.
        modified_at: When the place says it was last written, or None if it
            does not say. Must be timezone-aware.
        sha256: The SHA-256 of its bytes, as 64 lowercase hexadecimal
            characters; None if they were not read, such as for a
            delivery's file that cannot be read. The same digest is the same
            content, wherever and whenever it was sent.
    """

    location: str
    size: int | None = None
    modified_at: datetime | None = None
    sha256: str | None = None

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the location is empty, the size negative, the
                time naive, or the digest not 64 lowercase hexadecimal
                characters.
        """
        if not self.location:
            raise ValueError("a file's location must not be empty")
        if self.size is not None and self.size < 0:
            raise ValueError("a file's size must not be negative")
        if self.modified_at is not None:
            _require_aware("modified_at", self.modified_at)
        if self.sha256 is not None and not _SHA256.fullmatch(self.sha256):
            raise ValueError("a file's sha256 is 64 lowercase hexadecimal characters")

    def to_dict(self) -> dict[str, Any]:
        """Returns the file as a JSON-compatible dictionary."""
        modified_at = self.modified_at
        return {
            "location": self.location,
            "size": self.size,
            "modified_at": None if modified_at is None else modified_at.isoformat(),
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class Column:
    """A column's name, position and type, as a record holds it.

    The names are those of SQL's ``information_schema.columns``, so a column
    reads the same in every engine's tables.

    Attributes:
        column_name: The column's name.
        ordinal_position: Its position, from 1.
        data_type: Its type as text, as Arrow names it, such as ``"int64"``
            or ``"timestamp[us, tz=UTC]"``.
    """

    column_name: str
    ordinal_position: int
    data_type: str

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the name or the type is empty, or the position
                is less than 1.
            TypeError: If the position is not an integer.
        """
        if not self.column_name:
            raise ValueError("a column's name must not be empty")
        if not self.data_type:
            raise ValueError("a column's type must not be empty")
        if type(self.ordinal_position) is not int:
            raise TypeError("a column's position is an integer")
        if self.ordinal_position < 1:
            raise ValueError("a column's position counts from 1")

    def to_dict(self) -> dict[str, Any]:
        """Returns the column as a JSON-compatible dictionary."""
        return {
            "column_name": self.column_name,
            "ordinal_position": self.ordinal_position,
            "data_type": self.data_type,
        }


def _numbered(columns: Iterable[Column], what: str) -> tuple[Column, ...]:
    """Returns columns numbered 1, 2, ... in order, each name once."""
    numbered = tuple(columns)
    for position, column in enumerate(numbered, start=1):
        if not isinstance(column, Column):
            raise TypeError(f"{what} must be Column values")
        if column.ordinal_position != position:
            raise ValueError(f"{what} are numbered 1, 2, ... in order")
    if len({column.column_name for column in numbered}) != len(numbered):
        raise ValueError(f"{what} name each column once")
    return numbered


@dataclass(frozen=True, slots=True)
class DeliveryStep:
    """One step of deciding a delivery, such as whether it is there.

    Attributes:
        status: ``PASSED`` or ``FAILED`` once decided; ``NOT_RUN`` if it was
            not decided.
        statement: What the step expects, in words, such as
            ``"holdings can be read"``.
        message: What was found, in words, or why it was not decided; None
            when there is nothing to add.
        reason: Why it failed, as a code from :mod:`quollara.core.reasons`,
            such as ``"file_missing"``; given exactly when it failed.
        stopped_by: What stopped a step that was not decided: the step that
            failed, such as ``"availability"``, or ``"run"`` when the run
            stopped before it; given exactly when it was not decided.
        details: Facts about why it failed, under the keys the code's
            catalogue entry lists; empty unless it failed.
    """

    status: Status
    statement: str
    message: str | None = None
    reason: str | None = None
    stopped_by: StoppedBy | None = None
    details: Mapping[str, Detail] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the status, and that a failure says why.

        Raises:
            ValueError: If the status is ``WARNED`` or ``ERROR``, which a
                delivery's steps never have; the statement is empty; a
                reason is given for a step that did not fail, or missing for
                one that did, or is not written as a code; ``stopped_by`` is
                not given exactly for a step that was not decided, or is
                unknown; or details are given without a failure.
        """
        object.__setattr__(self, "status", Status(self.status))
        if self.status not in (Status.PASSED, Status.FAILED, Status.NOT_RUN):
            raise ValueError("a delivery step is passed, failed or not run")
        if not self.statement:
            raise ValueError("a delivery step says what it expects")
        failed = self.status is Status.FAILED
        if failed != (self.reason is not None):
            raise ValueError("a delivery step that failed says why, as a reason code")
        if self.reason is not None:
            check_code(self.reason)
        if (self.status is Status.NOT_RUN) != (self.stopped_by is not None):
            raise ValueError("a delivery step not decided says what stopped it")
        if self.stopped_by is not None and self.stopped_by not in STOPPED_BY:
            raise ValueError(f"stopped_by is one of {', '.join(STOPPED_BY)}")
        if self.details and not failed:
            raise ValueError("a delivery step has details only when it failed")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))


@dataclass(frozen=True, slots=True)
class DeliveryDefinition:
    """What a suite declared about its delivery, without this run's values.

    Two runs of the same declaration, such as on different days, share it,
    and its :attr:`version`.

    Attributes:
        adapter: How the delivery is looked for, such as
            ``"file_partition"``.
        adapter_version: The version of that adapter's meaning.
        min_rows: The fewest rows the delivery must hold.
        expected_columns: The columns it is expected to have, in order;
            empty if none are expected.
        order: ``"exact"`` if their order is expected, ``"any"`` if not;
            None without expected columns.
        extra: ``"fail"`` if other columns fail the expected schema,
            ``"allow"`` if not; None without expected columns.
    """

    adapter: str
    adapter_version: str
    min_rows: int
    expected_columns: tuple[Column, ...] = ()
    order: Literal["exact", "any"] | None = None
    extra: Literal["fail", "allow"] | None = None

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If the adapter or its version is empty, ``min_rows``
                is negative, the expected columns are not numbered in order
                or repeat a name, or ``order`` and ``extra`` are not given
                exactly with expected columns, or are unknown.
            TypeError: If ``min_rows`` is not an integer, or a column not a
                :class:`Column`.
        """
        if not self.adapter or not self.adapter_version:
            raise ValueError("a delivery's adapter and its version must not be empty")
        if type(self.min_rows) is not int:
            raise TypeError("min_rows must be an integer")
        if self.min_rows < 0:
            raise ValueError("min_rows must not be negative")
        columns = _numbered(self.expected_columns, "expected columns")
        object.__setattr__(self, "expected_columns", columns)
        given = (self.order is not None, self.extra is not None)
        if given != (bool(columns), bool(columns)):
            raise ValueError(
                "order and extra are given with expected columns, and only then"
            )
        if columns and self.order not in ("exact", "any"):
            raise ValueError("order is 'exact' or 'any'")
        if columns and self.extra not in ("fail", "allow"):
            raise ValueError("extra is 'fail' or 'allow'")

    @property
    def version(self) -> str:
        """The SHA-256 of the declaration, as the record holds it.

        It is the hash of :meth:`to_dict` without ``delivery_version``, as
        compact JSON with sorted keys, so a changed declaration has another.
        """
        declared = canonical_json(self._declared())
        return hashlib.sha256(declared.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        """Returns the definition as a JSON-compatible dictionary."""
        return {"delivery_version": self.version, **self._declared()}

    def _declared(self) -> dict[str, Any]:
        return {
            "adapter": self.adapter,
            "adapter_version": self.adapter_version,
            "min_rows": self.min_rows,
            "order": self.order,
            "extra": self.extra,
            "expected_columns": [column.to_dict() for column in self.expected_columns],
        }


@dataclass(frozen=True, slots=True)
class SchemaMismatch:
    """One way the source's columns differ from the expected columns.

    Attributes:
        kind: The kind of mismatch, from
            :data:`quollara.core.reasons.MISMATCHES`, such as
            ``"column_missing"``.
        message: The mismatch in words, such as ``"missing column
            currency"``.
        column_name: The column; None for ``columns_out_of_order``, which is
            about them all.
        expected: What was expected: the column's type; for
            ``columns_out_of_order``, the expected columns in order, joined
            by ``", "``. None for an extra column.
        observed: What the source has: the column's type; for
            ``columns_out_of_order``, its columns in order. None for a
            missing column, and for invalid values, read as the type
            expected.
        invalid: For invalid values, how many are invalid; otherwise None.
        values: For invalid values, of how many; otherwise None.
    """

    kind: MismatchKind
    message: str
    column_name: str | None = None
    expected: str | None = None
    observed: str | None = None
    invalid: int | None = None
    values: int | None = None

    def __post_init__(self) -> None:
        """Validates that the fields fit the kind.

        Raises:
            ValueError: If the kind is unknown, the message empty, a column
                named for ``columns_out_of_order`` or not for another kind,
                or the counts not given exactly for invalid values, from 1
                up to the values.
        """
        if self.kind not in _MISMATCH_KINDS:
            raise ValueError(
                f"a mismatch's kind is one of {', '.join(_MISMATCH_KINDS)}"
            )
        if not self.message:
            raise ValueError("a mismatch says what differs")
        if (self.column_name is None) != (self.kind == "columns_out_of_order"):
            raise ValueError("a mismatch names its column, unless it is the order")
        counted = self.kind == "column_values_invalid"
        if counted != (self.invalid is not None and self.values is not None):
            raise ValueError("invalid and values are the counts of invalid values")
        if not counted and (self.invalid is not None or self.values is not None):
            raise ValueError("invalid and values are the counts of invalid values")
        if counted and not 0 < (self.invalid or 0) <= (self.values or 0):
            raise ValueError("invalid values are from 1 up to the values")

    def to_dict(self) -> dict[str, Any]:
        """Returns the mismatch as a JSON-compatible dictionary."""
        return {
            "kind": self.kind,
            "column_name": self.column_name,
            "expected": self.expected,
            "observed": self.observed,
            "invalid": self.invalid,
            "values": self.values,
            "message": self.message,
        }


_MISMATCH_KINDS = tuple(entry.kind for entry in MISMATCHES)


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """What a run found about the delivery it checked, before any row check.

    A delivery is decided in steps, in order: is it there, can it be read,
    are its columns as expected, does it hold enough rows. Once one fails,
    the later ones are ``NOT_RUN``, stopped by it, and so is every row
    check.

    Attributes:
        definition: What the suite declared about the delivery.
        parameters: The values this run looked for, by name, such as
            ``{"file_date": date(2026, 11, 12)}``.
        looked_at: When the run looked. Must be timezone-aware.
        availability: Whether the delivery is there.
        readable: Whether it could be read.
        rows: Whether it holds at least ``min_rows`` rows.
        expected_schema: Whether its columns are as expected; None exactly
            when no columns are expected.
        schema_mismatches: How its columns differ from those expected, in
            the order: missing, extra, types, invalid values, order; given
            exactly when the expected schema failed.
        observed_rows: How many rows it holds; None if not counted.
        written_at: When its data was last written, as the source says;
            None where the source does not say it of the delivery itself,
            such as for part of a table.
        data_version: What identifies its data, such as
            ``"sha256:<digest>"`` for a file: the same version means the same
            data. None where the source has none for the delivery itself.
    """

    definition: DeliveryDefinition
    parameters: Mapping[str, Scalar]
    looked_at: datetime
    availability: DeliveryStep
    readable: DeliveryStep
    rows: DeliveryStep
    expected_schema: DeliveryStep | None = None
    schema_mismatches: tuple[SchemaMismatch, ...] = ()
    observed_rows: int | None = None
    written_at: datetime | None = None
    data_version: str | None = None

    def __post_init__(self) -> None:
        """Validates the fields, and that the steps were decided in order.

        Raises:
            ValueError: If the time is naive; the observed rows are
                negative; the expected schema's step is not given exactly
                with expected columns; mismatches are not given exactly
                when it failed; a step passed or failed after one that did
                not pass; a step not decided names another step than the
                one that failed, or the run after a failure; or the rows'
                outcome disagrees with the counts.
            TypeError: If the definition is not a :class:`DeliveryDefinition`,
                or a parameter's name is not text or its value not a scalar.
        """
        if not isinstance(self.definition, DeliveryDefinition):
            raise TypeError("a delivery's definition is a DeliveryDefinition")
        _require_aware("looked_at", self.looked_at)
        if self.written_at is not None:
            _require_aware("written_at", self.written_at)
        if self.observed_rows is not None and self.observed_rows < 0:
            raise ValueError("observed rows must not be negative")
        for name, value in self.parameters.items():
            if type(name) is not str or not name:
                raise TypeError("a delivery's parameters are named by text")
            if not isinstance(value, _SCALARS):
                raise TypeError("a delivery's parameters must be scalars")
        object.__setattr__(self, "parameters", MappingProxyType(dict(self.parameters)))
        if (self.expected_schema is None) == bool(self.definition.expected_columns):
            raise ValueError(
                "a delivery has an expected schema step with expected columns"
            )
        mismatches = tuple(self.schema_mismatches)
        object.__setattr__(self, "schema_mismatches", mismatches)
        schema_failed = (
            self.expected_schema is not None
            and self.expected_schema.status is Status.FAILED
        )
        if schema_failed != bool(mismatches):
            raise ValueError("a failed expected schema has its mismatches, and only it")
        failed: str | None = None
        previous = Status.PASSED
        for name, step in self.steps.items():
            if step.status is not Status.NOT_RUN and previous is not Status.PASSED:
                raise ValueError("a delivery is decided in order: there, readable, ...")
            if step.status is Status.NOT_RUN and step.stopped_by != (failed or "run"):
                raise ValueError(
                    "a step not decided is stopped by the step that failed"
                )
            if step.status is Status.FAILED:
                failed = name
            previous = step.status
        passed = self.rows.status is Status.PASSED
        if self.rows.status is not Status.NOT_RUN and (
            self.observed_rows is None
            or (self.observed_rows >= self.definition.min_rows) != passed
        ):
            raise ValueError("the rows' outcome must follow from the counts")

    @property
    def steps(self) -> Mapping[str, DeliveryStep]:
        """Each step by name, in the order they are decided.

        ``expected_schema`` is left out when no columns are expected.
        """
        steps = {"availability": self.availability, "readable": self.readable}
        if self.expected_schema is not None:
            steps["expected_schema"] = self.expected_schema
        steps["rows"] = self.rows
        return MappingProxyType(steps)

    @property
    def key(self) -> str | None:
        """Which delivery this is, such as ``"file_date=2026-11-12"``.

        The parameters as ``name=value``, sorted by name and joined by
        ``"/"``; None for a delivery without parameters. Text is quoted, as
        in ``region="north"``, so text never reads as a number, a date or
        another parameter. Every run of the same delivery, such as a rerun,
        has the same key.
        """
        if not self.parameters:
            return None
        return "/".join(
            f"{name}={_key_value(self.parameters[name])}"
            for name in sorted(self.parameters)
        )

    @property
    def status(self) -> Status:
        """``FAILED`` if a step failed, ``PASSED`` if all passed, else ``NOT_RUN``."""
        return Status.worst(step.status for step in self.steps.values())

    @property
    def failed_step(self) -> StoppedBy | None:
        """The step that failed, such as ``"availability"``; None if none did."""
        for name, step in self.steps.items():
            if step.status is Status.FAILED:
                return name  # type: ignore[return-value]
        return None

    @property
    def problem(self) -> str | None:
        """Why the delivery is not as expected, in a few words; None if it is.

        Such as ``"the delivery is not there"``, for reports and for row
        checks that did not run.
        """
        failed = self.failed_step
        return None if failed is None else problem_of(failed, self.definition.min_rows)


def problem_of(step: StoppedBy, min_rows: int) -> str:
    """Why a delivery is not as expected, in a few words, by the step that failed.

    Args:
        step: The delivery step that failed, such as ``"availability"``.
        min_rows: The fewest rows the delivery must hold.
    """
    rows = "1 row" if min_rows == 1 else f"{min_rows} rows"
    return {
        "availability": "the delivery is not there",
        "readable": "the delivery cannot be read",
        "expected_schema": "the delivery is not as expected",
        "rows": f"the delivery has fewer than {rows}",
    }[step]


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
            when, its files and its columns. For a delivery looked at but
            not read, where the run looked and what it found; None if the
            run neither read nor looked.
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
        missing: What counted as missing besides no value, for every check:
            the suite's ``missing=``.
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
    missing: Missing = field(default_factory=Missing)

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
                only a check stops; a check that did not run is not stopped
                by the delivery step that failed, or by the run when none
                did; a check did not run although the run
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
        stopper = None if delivery is None else delivery.failed_step
        if any(
            check.stopped_by not in (None, stopper or "run") for check in self.checks
        ):
            raise ValueError("a check that did not run says what stopped it")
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
        """Returns the result as a JSON-compatible dictionary: its record.

        The record is normalized, one header and lists of lines, so each list
        is a table once split. ``run`` is the header: the run's facts, its
        source's under ``source_``, and its delivery's under ``delivery_``.
        Each item of the lists carries ``run_id``:

        - ``delivery_steps``: each step of the delivery, by ``step``;
        - ``source_files`` and ``source_columns``: the source's files, by
          ``location``, and its columns, by ``column_name``;
        - ``schema_mismatches``: how the columns differ from those expected,
          by ``kind`` and ``column_name``;
        - ``checks``, ``warnings`` and ``engine_jobs``, with their
          zero-based ``position``.

        ``check_definitions`` holds each check's definition once, as its
        ``check_version`` names it, and ``delivery_definition`` the
        delivery's, as ``run.delivery_version`` names it (None without a
        ``delivery=``). Every field is declared by the packaged JSON Schema.

        Timestamps are ISO-8601 strings with their UTC offset, and enums are
        their string values. Measurements and parameters are exact text with
        types; counts stay integers. No data rows are included.
        """
        run_id = self.run_id
        run: dict[str, Any] = {
            "run_id": run_id,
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
            "missing": self.missing.to_dict(),
        }
        source = self.source
        if source is not None:
            run.update(source.to_dict())
        else:
            run.update(dict.fromkeys(_SOURCE_KEYS))
            run["source_details"] = {}
        delivery = self.delivery
        run.update(
            {
                "delivery_key": None if delivery is None else delivery.key,
                "delivery_version": None
                if delivery is None
                else delivery.definition.version,
                "delivery_status": None if delivery is None else delivery.status.value,
                "delivery_looked_at": None
                if delivery is None
                else delivery.looked_at.isoformat(),
                "delivery_rows": None if delivery is None else delivery.observed_rows,
                "delivery_written_at": None
                if delivery is None or delivery.written_at is None
                else delivery.written_at.isoformat(),
                "delivery_data_version": None
                if delivery is None
                else delivery.data_version,
                "delivery_parameters": None
                if delivery is None
                else {k: _text(v) for k, v in delivery.parameters.items()},
                "delivery_parameter_types": None
                if delivery is None
                else {k: _type_of(v) for k, v in delivery.parameters.items()},
            }
        )
        head = {"run_id": run_id}
        return {
            "schema_version": SCHEMA_VERSION,
            "run": run,
            "delivery_steps": []
            if delivery is None
            else [
                {
                    **head,
                    "step": name,
                    "status": step.status.value,
                    "reason": step.reason,
                    "stopped_by": step.stopped_by,
                    "statement": step.statement,
                    "message": step.message,
                    "details": dict(step.details),
                }
                for name, step in delivery.steps.items()
            ],
            "source_files": []
            if source is None
            else [{**head, **item.to_dict()} for item in source.files],
            "source_columns": []
            if source is None
            else [{**head, **column.to_dict()} for column in source.columns],
            "schema_mismatches": []
            if delivery is None
            else [{**head, **item.to_dict()} for item in delivery.schema_mismatches],
            "checks": [
                {**head, "position": position, **check.to_dict()}
                for position, check in enumerate(self.checks)
            ],
            "warnings": [
                {**head, "position": position, **warning.to_dict()}
                for position, warning in enumerate(self.warnings)
            ],
            "engine_jobs": [
                {**head, "position": position, **job.to_dict()}
                for position, job in enumerate(self.engine_jobs)
            ],
            "check_definitions": [
                definition.to_dict() for definition in self.check_definitions
            ],
            "delivery_definition": None
            if delivery is None
            else delivery.definition.to_dict(),
        }


_SOURCE_KEYS = (
    "source_name",
    "source_kind",
    "source_taken_at",
    "source_data_as_of",
    "source_modified_at",
    "source_fingerprint_kind",
    "source_fingerprint",
    "source_fingerprint_covers",
    "source_consistency",
    "engine_version",
)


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


def _instant(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _require_aware(label: str, moment: datetime) -> None:
    if moment.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")


def _key_value(value: Scalar) -> str | None:
    """Encodes a delivery's value for its key: text quoted, others exact."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return _text(value)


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
