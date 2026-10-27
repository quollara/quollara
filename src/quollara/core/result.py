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

from quollara.core.errors import ChecksFailedError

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
            "minimum": _json(self.minimum),
            "minimum_type": _type_of(self.minimum),
            "maximum": _json(self.maximum),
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
        definition: The rule's own statement, generated from its
            parameters, such as a pattern. Defaults to ``description``.
        observed: The value the check observed, if any.
        unit: What kind of quantity ``observed`` is, if the rule says.
        required: The range ``observed`` had to be in to pass, if the rule
            decided by one.
        failing_count: The number of failing values or rows, if applicable.
        skipped: How many rows the check skipped because a value it needs is
            missing; they neither passed nor failed. None for an ``ERROR``,
            or a check that does not judge rows one by one.
        missing_columns: The columns that were missing in the skipped rows.
        applies_to: How many rows the check's ``where=`` condition selected;
            None for a check without one, or an ``ERROR``.
        message: Additional detail about the outcome.
        error: Why the check could not run. Set if and only if ``status`` is
            ``ERROR``.
        exported_rows: How many of the check's failing rows were exported,
            or None if they were not exported.
    """

    check_id: str
    rule_type: str
    description: str
    columns: tuple[str, ...]
    severity: Severity
    status: Status
    definition: str = ""
    observed: Scalar = None
    unit: Unit | None = None
    required: Requirement | None = None
    failing_count: int | None = None
    skipped: int | None = None
    missing_columns: tuple[str, ...] = ()
    applies_to: int | None = None
    message: str | None = None
    error: str | None = None
    exported_rows: int | None = None

    def __post_init__(self) -> None:
        """Fills in the definition, and validates ``error``.

        Raises:
            ValueError: If ``error`` is set without an ``ERROR`` status, or
                missing with one.
        """
        if not self.definition:
            object.__setattr__(self, "definition", self.description)
        if (self.status is Status.ERROR) != (self.error is not None):
            raise ValueError("error must be set if and only if status is ERROR")

    def to_dict(self) -> dict[str, Any]:
        """Returns the result as a JSON-compatible dictionary.

        ``observed_type`` names the observed value's type, or is None for no
        value, so a reader can decode values that JSON holds as strings:
        ``"decimal"``, ``"date"``, ``"datetime"``, ``"time"``, ``"duration"``,
        and the ``"NaN"`` and infinities of a ``"float"``. The other types are
        ``"boolean"``, ``"integer"``, and ``"string"``.

        ``unit`` is ``"share"``, ``"count"``, or None. ``required`` is the
        range ``observed`` had to be in, as :meth:`Requirement.to_dict`, or
        None for a check that did not decide by a range. ``skipped`` is the
        number of rows skipped for a missing value, or None, and
        ``missing_columns`` the columns that were missing in them.
        ``applies_to`` is the number of rows a ``where=`` condition selected,
        or None.
        """
        return {
            "check_id": self.check_id,
            "rule_type": self.rule_type,
            "description": self.description,
            "definition": self.definition,
            "columns": list(self.columns),
            "severity": self.severity.value,
            "status": self.status.value,
            "observed": _json(self.observed),
            "observed_type": _type_of(self.observed),
            "unit": self.unit.value if self.unit is not None else None,
            "required": self.required.to_dict() if self.required else None,
            "failing_count": self.failing_count,
            "skipped": self.skipped,
            "missing_columns": list(self.missing_columns),
            "applies_to": self.applies_to,
            "message": self.message,
            "error": self.error,
            "exported_rows": self.exported_rows,
        }


@dataclass(frozen=True, slots=True)
class SnapshotInfo:
    """What a run checked: where the data came from, and when.

    Attributes:
        source: Where the data was read from, such as a path, a URL, or
            ``"in-memory DataFrame"``.
        taken_at: When the snapshot was complete. Must be timezone-aware.
        modified_at: When the source says the data last changed, or None if
            it does not say. Must be timezone-aware.
        sha256: The SHA-256 digest of the bytes read, as 64 lowercase
            hexadecimal characters, or None for data not read as bytes, such
            as in-memory data.
        details: Source-specific interpretation details, such as an archive
            member or text encoding. Copied into an immutable mapping.
        unreadable_columns: Columns that could not be read as declared, with
            why; they were read as text. Copied into an immutable mapping.
    """

    source: str
    taken_at: datetime
    modified_at: datetime | None = None
    sha256: str | None = None
    details: Mapping[str, str] = field(default_factory=dict)
    unreadable_columns: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the fields.

        Raises:
            ValueError: If ``source`` is empty, a timestamp is naive, or
                ``sha256`` is not 64 lowercase hexadecimal characters, or a
                detail key is empty.
            TypeError: If a detail key or value is not a string.
        """
        if not self.source:
            raise ValueError("source must be a non-empty string")
        _require_aware("taken_at", self.taken_at)
        if self.modified_at is not None:
            _require_aware("modified_at", self.modified_at)
        if self.sha256 is not None and not re.fullmatch("[0-9a-f]{64}", self.sha256):
            raise ValueError("sha256 must be 64 lowercase hexadecimal characters")
        for key, value in self.details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("snapshot details must map strings to strings")
            if not key:
                raise ValueError("snapshot detail keys must not be empty")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))
        for key, value in self.unreadable_columns.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("unreadable columns must map names to reasons")
        unreadable = MappingProxyType(dict(self.unreadable_columns))
        object.__setattr__(self, "unreadable_columns", unreadable)

    def to_dict(self) -> dict[str, Any]:
        """Returns the snapshot record as a JSON-compatible dictionary."""
        modified_at = self.modified_at
        record: dict[str, Any] = {
            "source": self.source,
            "taken_at": self.taken_at.isoformat(),
            "modified_at": modified_at.isoformat() if modified_at is not None else None,
            "sha256": self.sha256,
        }
        if self.details:
            record["details"] = dict(self.details)
        if self.unreadable_columns:
            record["unreadable_columns"] = dict(self.unreadable_columns)
        return record


@dataclass(frozen=True, slots=True)
class FailingRowsResult:
    """What became of a run's failing rows at the destination it was given.

    Attributes:
        location: Where the rows are kept, such as ``"memory"`` or a file's
            path, whether or not this run saved any.
        rows: How many rows this run saved, each once however many checks
            it failed; None if it saved none.
        error: Why the rows could not be saved, or None.
        left_out: Columns the destination cannot hold, so did not save, with
            why. Copied into an immutable mapping.
    """

    location: str
    rows: int | None = None
    error: str | None = None
    left_out: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the outcome.

        Raises:
            ValueError: If both ``rows`` and ``error`` are set, or ``rows`` is
                negative.
        """
        if self.rows is not None and self.error is not None:
            raise ValueError("failing rows cannot be both saved and not saved")
        if self.rows is not None and self.rows < 0:
            raise ValueError("rows must not be negative")
        object.__setattr__(self, "left_out", MappingProxyType(dict(self.left_out)))

    @property
    def saved(self) -> bool:
        """True if this run's rows were saved."""
        return self.rows is not None

    def to_dict(self) -> dict[str, Any]:
        """Returns the outcome as a JSON-compatible dictionary."""
        return {
            "location": self.location,
            "rows": self.rows,
            "error": self.error,
            "left_out": dict(self.left_out),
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
            writes. Must be timezone-aware.
        row_count: Number of rows read: the dataset's, or those ``where``
            selects. ``None`` if the data could not be read.
        checks: The result of every check in the suite, in suite order.
        snapshot: The snapshot of the dataset that the checks ran on, or
            None if no snapshot could be taken.
        read_error: Why the data could not be read, or None. Then no check
            ran.
        runtime_error: Why the runtime failed after reading, or None. Then
            no check ran.
        failing_rows: What became of the failing rows, or None if the run
            was given no destination for them.
        where: The suite's ``where=`` condition in words, such as
            ``"day is 2026-10-27"``, or None if the run checked every row.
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
    snapshot: SnapshotInfo | None = None
    read_error: str | None = None
    runtime_error: str | None = None
    failing_rows: FailingRowsResult | None = None
    where: str | None = None

    def __post_init__(self) -> None:
        """Validates the timestamps, and that nothing went undone unexplained.

        Raises:
            ValueError: If a timestamp is naive, or the run finished before it
                started; or a check did not run, or no failing rows were
                saved without an error, while the run has no read or runtime
                error.
        """
        _require_aware("started_at", self.started_at)
        _require_aware("finished_at", self.finished_at)
        if self.finished_at < self.started_at:
            raise ValueError("finished_at must not be earlier than started_at")
        if self.read_error is None and self.runtime_error is None:
            if any(check.status is Status.NOT_RUN for check in self.checks):
                raise ValueError("a check did not run, but the run has no error")
            rows = self.failing_rows
            if rows is not None and not rows.saved and rows.error is None:
                raise ValueError("no failing rows were saved, but the run has no error")

    @property
    def passed(self) -> bool:
        """True unless a check or run operation failed; warnings still pass."""
        return self.status.is_passing

    @property
    def status(self) -> Status:
        """The run's status, ranked ERROR > FAILED > NOT_RUN > WARNED > PASSED.

        A read or runtime error, or failing rows that could not be saved, make
        the run ERROR whatever its checks' statuses. Otherwise this is the
        worst check status; a run with no checks has passed.
        """
        if self.read_error is not None or self.runtime_error is not None:
            return Status.ERROR
        if self.failing_rows is not None and self.failing_rows.error is not None:
            return Status.ERROR
        return Status.worst(check.status for check in self.checks)

    @property
    def duration(self) -> timedelta:
        """How long the run took, including requested failing-row writes."""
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
                check that did not pass and its status, plus run-level errors.
        """
        if self.passed:
            return
        not_passing = [c for c in self.checks if not c.status.is_passing]
        details = ", ".join(f"{c.check_id} ({c.status.value})" for c in not_passing)
        reasons = []
        if not_passing:
            reasons.append(
                f"{len(not_passing)} of {len(self.checks)} checks did not pass: "
                f"{details}"
            )
        if self.read_error is not None:
            reasons.append(f"read error: {self.read_error}")
        if self.runtime_error is not None:
            reasons.append(f"runtime error: {self.runtime_error}")
        if self.failing_rows is not None and self.failing_rows.error is not None:
            reasons.append(f"failing rows not saved: {self.failing_rows.error}")
        message = f"suite {self.suite!r} did not pass: {'; '.join(reasons)}"
        raise ChecksFailedError(message, self)

    def to_dict(self) -> dict[str, Any]:
        """Returns the result as a JSON-compatible dictionary.

        The dictionary starts with ``schema_version``, which identifies its
        shape. Adding a field keeps the version, so consumers should ignore
        fields they do not know. Removing, renaming, or retyping a field, or
        changing what a value means, increments it.

        Timestamps are ISO-8601 strings with their UTC offset, and enums are
        their string values.
        """
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "suite": self.suite,
            "dataset": self.dataset,
            "where": self.where,
            "runtime": self.runtime,
            "quollara_version": self.quollara_version,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "duration_seconds": self.duration.total_seconds(),
            "row_count": self.row_count,
            "snapshot": self.snapshot.to_dict() if self.snapshot is not None else None,
            "status": self.status.value,
            "passed": self.passed,
            "status_counts": {s.value: n for s, n in self.status_counts.items()},
            "read_error": self.read_error,
            "runtime_error": self.runtime_error,
            "failing_rows": (
                self.failing_rows.to_dict() if self.failing_rows is not None else None
            ),
            "checks": [check.to_dict() for check in self.checks],
        }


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


def _json(value: Scalar) -> Any:
    """Encodes a value so that strict JSON (``allow_nan=False``) accepts it."""
    match value:
        case float() if math.isnan(value):
            return "NaN"
        case float() if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        case Decimal():
            return str(value)
        case datetime() | date() | time():
            return value.isoformat()
        case timedelta():
            return _iso_duration(value)
        case _:
            return value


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
