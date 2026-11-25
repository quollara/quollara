"""Read the published run record as presentation data, without execution."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal, DecimalException
from functools import cache
from importlib.resources import files
from typing import Any, NoReturn

from jsonschema import Draft202012Validator, FormatChecker

from quollara.core.definition import CheckDefinition
from quollara.core.errors import ErrorType
from quollara.core.missing import Missing
from quollara.core.result import (
    SCHEMA_VERSION,
    CheckResult,
    Column,
    DeliveryDefinition,
    DeliveryResult,
    DeliveryStep,
    EngineJob,
    ErrorInfo,
    Requirement,
    RunResult,
    Scalar,
    SchemaMismatch,
    Severity,
    SourceFile,
    SourceInfo,
    Status,
    Step,
    Unit,
    _text,
)

type RecordInput = RunResult | Mapping[str, Any]
"""A live result or a decoded JSON document; never a file or JSON string."""

_SOURCE_FIELDS = (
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
_DELIVERY_FIELDS = (
    "delivery_key",
    "delivery_version",
    "delivery_status",
    "delivery_looked_at",
    "delivery_rows",
    "delivery_written_at",
    "delivery_data_version",
    "delivery_parameters",
    "delivery_parameter_types",
)
# The lists of a record whose items are about the run's source or delivery.
_SOURCE_LISTS = ("source_files", "source_columns")
_DELIVERY_LISTS = ("delivery_steps", "schema_mismatches")
_COUNTS = ("applies_to", "passing", "failing", "skipped", "invalid")
_FORMATS = FormatChecker()
_INSTANT = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?"
    r"(?:Z|[+-]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?)"
)


@_FORMATS.checks("date-time", raises=(ValueError, TypeError))
def _aware(value: object) -> bool:
    # The optional RFC3339 dependency is unnecessary: our instants are
    # Python ISO timestamps, including microseconds and explicit offsets.
    if not isinstance(value, str):
        return True
    return (
        _INSTANT.fullmatch(value) is not None
        and datetime.fromisoformat(value).utcoffset() is not None
    )


@cache
def _schema() -> dict[str, Any]:
    resource = files("quollara.core").joinpath("schemas/run-record.schema.json")
    result: dict[str, Any] = json.loads(resource.read_text(encoding="utf-8"))
    return result


def schema() -> dict[str, Any]:
    """Returns an independent copy of the current run-record JSON Schema."""
    return deepcopy(_schema())


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(_schema(), format_checker=_FORMATS)


def as_result(value: RecordInput) -> RunResult:
    """Returns a live result as it is, or reads a saved document.

    A ``RunResult`` checks itself when it is created, so only a document
    from outside is validated, by :func:`read`.

    Raises:
        ValueError: If a document is not a supported, consistent run record.
    """
    return value if isinstance(value, RunResult) else read(value)


def read(value: RecordInput) -> RunResult:
    """Validates a record and decodes its presentation values.

    No source is read and no check is executed. A live result is validated
    through its ``to_dict()``; malformed records never acquire invented
    counts or a different status during reconstruction.

    Args:
        value: A live result or decoded JSON document of the current version.

    Returns:
        The result values needed to render a report.

    Raises:
        ValueError: If the input is not a supported, consistent run record.
            The message identifies a field or constraint, never its value.
    """
    document = value.to_dict() if isinstance(value, RunResult) else value
    if not isinstance(document, Mapping):
        _invalid("document", "expected a decoded JSON object")
    document = dict(document)
    with _fields("document", "expected strict JSON values"):
        encoded = json.dumps(document, ensure_ascii=False, allow_nan=False)
        encoded.encode("utf-8")
        # dumps() alone silently turns numeric object keys into strings.
        # A decoded document must survive JSON without such coercion.
        if json.loads(encoded) != document:
            raise ValueError
    if (
        type(document.get("schema_version")) is not int
        or document.get("schema_version") != SCHEMA_VERSION
    ):
        _invalid("schema_version", "unsupported record version")
    failure = next(_validator().iter_errors(document), None)
    if failure is not None:
        # Detail keys are supplied by a connector and can themselves contain
        # values. Only name the declared field in diagnostic paths.
        parts = []
        for part in failure.absolute_path:
            parts.append(str(part))
            if part in (
                "details",
                "source_details",
                "check_definitions",
                "labels",
                "delivery_parameters",
            ):
                break
        if failure.validator == "required" and len(parts) == len(failure.absolute_path):
            # The schema names the field, so naming it quotes no value.
            absent = [
                name for name in failure.validator_value if name not in failure.instance
            ]
            _invalid("/".join([*parts, absent[0]]), "missing")
        path = "/".join(parts) or "document"
        _invalid(path, f"does not satisfy {failure.validator}")

    run = document["run"]
    _integers(run, ("rows_read", "delivery_rows"), "run")
    for name in (*_SOURCE_LISTS, *_DELIVERY_LISTS):
        for position, row in enumerate(document[name]):
            if row["run_id"] != run["run_id"]:
                _invalid(f"{name}/{position}/run_id", "does not match the run")
    definitions = {}
    for row in document["check_definitions"]:
        with _fields("check_definitions", "invalid definition or version"):
            definition = CheckDefinition.from_dict(row)
        if definition.check_version in definitions:
            _invalid("check_definitions", "duplicate check version")
        definitions[definition.check_version] = definition
    checks = tuple(
        _check(row, run, position, definitions)
        for position, row in enumerate(document["checks"])
    )
    if set(definitions) != {c.check_version for c in checks}:
        _invalid("check_definitions", "unreferenced definition")
    if len({check.check_id for check in checks}) != len(checks):
        _invalid("checks", "duplicate check IDs")
    warnings = []
    for position, row in enumerate(document["warnings"]):
        _identity(row, run, position, f"warnings/{position}")
        warnings.append(_problem(row))
    jobs = []
    for position, row in enumerate(document["engine_jobs"]):
        _identity(row, run, position, f"engine_jobs/{position}")
        jobs.append(EngineJob(Step(row["step"]), row["job_id"]))
    selected = _slice(run)
    delivery = _delivery(document)
    source = _source(document)
    with _fields("run", "inconsistent timestamps, lifecycle, error, or slice"):
        restored = RunResult(
            run_id=run["run_id"],
            suite=run["suite"],
            dataset=run["dataset"],
            runtime=run["runtime"],
            quollara_version=run["quollara_version"],
            started_at=datetime.fromisoformat(run["started_at"]),
            finished_at=datetime.fromisoformat(run["finished_at"]),
            row_count=run["rows_read"],
            checks=checks,
            source=source,
            error=_problem(run["error"]) if run["error"] is not None else None,
            warnings=tuple(warnings),
            where=run["where"],
            slice=selected,
            labels=run["labels"],
            engine_jobs=tuple(jobs),
            delivery=delivery,
            missing=_missing(run["missing"]),
        )
    if restored.status.value != run["status"]:
        _invalid("run/status", "disagrees with the checks and run error")
    if restored.suite_version != run["suite_version"]:
        _invalid("run/suite_version", "disagrees with the check IDs and versions")
    return restored


def _identity(
    row: Mapping[str, Any], run: Mapping[str, Any], position: int, path: str
) -> None:
    _integers(row, ("position",), path)
    if row["run_id"] != run["run_id"]:
        _invalid(f"{path}/run_id", "does not match the run")
    if row["position"] != position:
        _invalid(f"{path}/position", "does not match its array position")


def _integers(row: Mapping[str, Any], keys: tuple[str, ...], path: str) -> None:
    # JSON Schema treats 1.0 as an integer; the record keeps counts as JSON
    # integers so that replay and Arrow conversion never coerce them.
    for key in keys:
        if row[key] is not None and type(row[key]) is not int:
            _invalid(f"{path}/{key}", "expected an integer")


def _check(
    row: Mapping[str, Any],
    run: Mapping[str, Any],
    position: int,
    definitions: Mapping[str, CheckDefinition],
) -> CheckResult:
    path = f"checks/{position}"
    _identity(row, run, position, path)
    _integers(row, _COUNTS, path)
    version = row["check_version"]
    if version not in definitions:
        _invalid(f"{path}/check_version", "missing definition")
    decided = row["status"] not in ("error", "not_run")
    if decided and (row["applies_to"] is None or row["invalid"] is None):
        _invalid(path, "a decided check needs applicable and invalid counts")
    if not decided and any(row[key] is not None for key in _COUNTS):
        _invalid(path, "an undecided check has no counts")
    if (
        row["applies_to"] is not None
        and run["rows_read"] is not None
        and row["applies_to"] > run["rows_read"]
    ):
        _invalid(f"{path}/applies_to", "exceeds the rows read")
    observed = _scalar(row, "observed", path)
    low = _scalar(row, "required_minimum", path)
    high = _scalar(row, "required_maximum", path)
    with _fields(path, "inconsistent counts, requirement, or check error"):
        check = CheckResult(
            check_id=row["check_id"],
            rule_type=row["rule_type"],
            definition=definitions[version],
            description=row["description"],
            statement=row["statement"],
            columns=tuple(row["columns"]),
            severity=Severity(row["severity"]),
            status=Status(row["status"]),
            observed=observed,
            unit=Unit(row["unit"]) if row["unit"] is not None else None,
            required=Requirement(low, high)
            if low is not None or high is not None
            else None,
            applies_to=row["applies_to"],
            passing=row["passing"],
            failing=row["failing"],
            skipped=row["skipped"],
            invalid=row["invalid"],
            missing_columns=tuple(row["missing_columns"]),
            invalid_columns=tuple(row["invalid_columns"]),
            message=row["message"],
            error=_problem(row["error"]) if row["error"] is not None else None,
            stopped_by=row["stopped_by"],
        )
    if check.statement != row["statement"]:
        _invalid(f"{path}/statement", "cannot substitute the description")
    return check


def _slice(run: Mapping[str, Any]) -> dict[str, Scalar] | None:
    values, kinds = run["slice"], run["slice_types"]
    if values is None or kinds is None:
        if values is not None or kinds is not None:
            _invalid("run/slice", "slice and slice_types must be present together")
        return None
    if values.keys() != kinds.keys():
        _invalid("run/slice_types", "must name the columns of slice")
    selected = {}
    for column, text in values.items():
        with _fields("run/slice", "invalid scalar encoding"):
            value = _decode(text, kinds[column])
            if _text(value) != text:
                raise ValueError
        selected[column] = value
    return selected


def _delivery(document: Mapping[str, Any]) -> DeliveryResult | None:
    run = document["run"]
    if run["delivery_version"] is None:
        if (
            any(run[key] is not None for key in _DELIVERY_FIELDS)
            or document["delivery_definition"] is not None
            or any(document[name] for name in _DELIVERY_LISTS)
        ):
            _invalid("run/delivery_version", "a delivery's facts need its version")
        return None
    declared = document["delivery_definition"]
    if declared is None:
        _invalid("delivery_definition", "missing for the run's delivery")
    _integers(declared, ("min_rows",), "delivery_definition")
    for position, column in enumerate(declared["expected_columns"]):
        _integers(column, ("ordinal_position",), f"expected_columns/{position}")
    with _fields("delivery_definition", "inconsistent definition"):
        definition = DeliveryDefinition(
            adapter=declared["adapter"],
            adapter_version=declared["adapter_version"],
            min_rows=declared["min_rows"],
            expected_columns=tuple(_column(c) for c in declared["expected_columns"]),
            order=declared["order"],
            extra=declared["extra"],
        )
    if definition.version != declared["delivery_version"]:
        _invalid(
            "delivery_definition/delivery_version", "disagrees with the definition"
        )
    if definition.version != run["delivery_version"]:
        _invalid("run/delivery_version", "disagrees with the delivery definition")
    values, kinds = run["delivery_parameters"], run["delivery_parameter_types"]
    if values is None or kinds is None or values.keys() != kinds.keys():
        _invalid("run/delivery_parameter_types", "must name the parameters")
    parameters = {}
    for name, text in values.items():
        with _fields("run/delivery_parameters", "invalid scalar encoding"):
            value = _decode(text, kinds[name])
            if _text(value) != text:
                raise ValueError
        parameters[name] = value
    steps: dict[str, DeliveryStep] = {}
    for position, row in enumerate(document["delivery_steps"]):
        if row["step"] in steps:
            _invalid(f"delivery_steps/{position}/step", "repeats a step")
        with _fields(f"delivery_steps/{position}", "inconsistent step"):
            steps[row["step"]] = DeliveryStep(
                Status(row["status"]),
                row["statement"],
                row["message"],
                reason=row["reason"],
                stopped_by=row["stopped_by"],
                details=row["details"],
            )
    expected = ["availability", "readable", "rows"]
    if definition.expected_columns:
        expected.insert(2, "expected_schema")
    if list(steps) != expected:
        _invalid("delivery_steps", "must be the delivery's steps, in order")
    mismatches = []
    for position, row in enumerate(document["schema_mismatches"]):
        _integers(row, ("invalid", "values"), f"schema_mismatches/{position}")
        with _fields(f"schema_mismatches/{position}", "inconsistent mismatch"):
            mismatches.append(
                SchemaMismatch(
                    row["kind"],
                    row["message"],
                    row["column_name"],
                    expected=row["expected"],
                    observed=row["observed"],
                    invalid=row["invalid"],
                    values=row["values"],
                )
            )
    with _fields("delivery_steps", "inconsistent steps, order or counts"):
        delivery = DeliveryResult(
            definition=definition,
            parameters=parameters,
            looked_at=datetime.fromisoformat(run["delivery_looked_at"]),
            availability=steps["availability"],
            readable=steps["readable"],
            expected_schema=steps.get("expected_schema"),
            rows=steps["rows"],
            schema_mismatches=tuple(mismatches),
            observed_rows=run["delivery_rows"],
            written_at=_instant(run["delivery_written_at"]),
            data_version=run["delivery_data_version"],
        )
    if delivery.status.value != run["delivery_status"]:
        _invalid("run/delivery_status", "disagrees with its steps")
    if delivery.key != run["delivery_key"]:
        _invalid("run/delivery_key", "disagrees with its parameters")
    return delivery


def _missing(row: Mapping[str, Any]) -> Missing:
    with _fields("run/missing", "invalid kind or marker"):
        return Missing.from_dict(row)


def _column(row: Mapping[str, Any]) -> Column:
    return Column(row["column_name"], row["ordinal_position"], row["data_type"])


def _source(document: Mapping[str, Any]) -> SourceInfo | None:
    run = document["run"]
    if run["source_name"] is None:
        if (
            any(run[key] is not None for key in _SOURCE_FIELDS)
            or run["source_details"]
            or any(document[name] for name in _SOURCE_LISTS)
        ):
            _invalid("run/source_name", "a source's facts need its name")
        return None
    files = []
    for position, row in enumerate(document["source_files"]):
        _integers(row, ("size",), f"source_files/{position}")
        with _fields(f"source_files/{position}", "invalid file"):
            files.append(
                SourceFile(
                    row["location"],
                    row["size"],
                    _instant(row["modified_at"]),
                    row["sha256"],
                )
            )
    columns = []
    for position, row in enumerate(document["source_columns"]):
        _integers(row, ("ordinal_position",), f"source_columns/{position}")
        with _fields(f"source_columns/{position}", "invalid column"):
            columns.append(_column(row))
    with _fields("run", "inconsistent source"):
        return SourceInfo(
            name=run["source_name"],
            kind=run["source_kind"],
            taken_at=_instant(run["source_taken_at"]),
            data_as_of=_instant(run["source_data_as_of"]),
            modified_at=_instant(run["source_modified_at"]),
            fingerprint_kind=run["source_fingerprint_kind"],
            fingerprint=run["source_fingerprint"],
            fingerprint_covers=run["source_fingerprint_covers"],
            consistency=run["source_consistency"],
            engine_version=run["engine_version"],
            details=run["source_details"],
            files=tuple(files),
            columns=tuple(columns),
        )


def _instant(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _problem(row: Mapping[str, Any]) -> ErrorInfo:
    return ErrorInfo(
        step=Step(row["step"]),
        type=ErrorType(row["type"]),
        raised_by=row["raised_by"],
        cause=row["cause"],
        engine_code=row["engine_code"],
        message=row["message"],
        details=row["details"],
    )


def _scalar(row: Mapping[str, Any], key: str, path: str) -> Scalar:
    value, kind = row[key], row[f"{key}_type"]
    if value is None or kind is None:
        if value is not None or kind is not None:
            _invalid(f"{path}/{key}", "value and type must be present together")
        return None
    with _fields(f"{path}/{key}", "invalid scalar encoding"):
        decoded = _decode(value, kind)
        # A parser may accept extra precision, whitespace, alternate forms,
        # or an overflowing float. Never silently change the stored value.
        if _text(decoded) != value:
            _invalid(f"{path}/{key}", "expected the exact scalar encoding")
    return decoded


def _decode(value: str, kind: str) -> Scalar:
    match kind:
        case "boolean":
            if value not in ("true", "false"):
                raise ValueError
            return value == "true"
        case "integer":
            return int(value)
        case "float":
            return float(value)
        case "decimal":
            return Decimal(value)
        case "string":
            return value
        case "date":
            return date.fromisoformat(value)
        case "datetime":
            return datetime.fromisoformat(value)
        case "time":
            return time.fromisoformat(value)
        case "duration":
            found = re.fullmatch(r"(-?)PT([0-9]+)(?:\.([0-9]{1,6}))?S", value)
            if found is None:
                raise ValueError
            sign, seconds, fraction = found.groups()
            duration = timedelta(
                seconds=int(seconds), microseconds=int((fraction or "").ljust(6, "0"))
            )
            return -duration if sign else duration
    raise ValueError  # The schema refuses unknown type names.


def _invalid(path: str, reason: str) -> NoReturn:
    raise ValueError(f"Invalid run record at {path}: {reason}.") from None


@contextmanager
def _fields(path: str, reason: str) -> Iterator[None]:
    try:
        yield
    except (ValueError, TypeError, OverflowError, DecimalException):
        _invalid(path, reason)
