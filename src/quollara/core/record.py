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
from quollara.core.result import (
    SCHEMA_VERSION,
    CheckResult,
    Column,
    DeliveryResult,
    EngineJob,
    ErrorInfo,
    Expectation,
    Found,
    Requirement,
    RunResult,
    Scalar,
    SchemaResult,
    Severity,
    SourceInfo,
    Status,
    Step,
    Unit,
    _text,
)

type RecordInput = RunResult | Mapping[str, Any]
"""A live result or a decoded JSON document; never a file or JSON string."""

_SOURCE_FIELDS = (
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
            if part in ("details", "source_details", "definitions", "labels"):
                break
        path = "/".join(parts) or "document"
        _invalid(path, f"does not satisfy {failure.validator}")

    run = document["run"]
    _integers(run, ("rows_read",), "run")
    definitions = {}
    for row in document["definitions"]:
        with _fields("definitions", "invalid definition or version"):
            definition = CheckDefinition.from_dict(row)
        if definition.check_version in definitions:
            _invalid("definitions", "duplicate check version")
        definitions[definition.check_version] = definition
    checks = tuple(
        _check(row, run, position, definitions)
        for position, row in enumerate(document["checks"])
    )
    if set(definitions) != {c.check_version for c in checks}:
        _invalid("definitions", "unreferenced definition")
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
    delivery = _delivery(document["delivery"])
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
            source=_source(run),
            error=_problem(run["error"]) if run["error"] is not None else None,
            warnings=tuple(warnings),
            where=run["where"],
            slice=selected,
            labels=run["labels"],
            engine_jobs=tuple(jobs),
            delivery=delivery,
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


def _delivery(row: Mapping[str, Any] | None) -> DeliveryResult | None:
    if row is None:
        return None
    available = row["availability"]
    values, kinds = available["parameters"], available["parameter_types"]
    if values.keys() != kinds.keys():
        _invalid("delivery/availability/parameter_types", "must name the parameters")
    parameters = {}
    for name, text in values.items():
        with _fields("delivery/availability/parameters", "invalid scalar encoding"):
            value = _decode(text, kinds[name])
            if _text(value) != text:
                raise ValueError
        parameters[name] = value
    _integers(row["rows"], ("min_rows", "observed"), "delivery/rows")
    for position, item in enumerate(available["found"]):
        _integers(item, ("size",), f"delivery/availability/found/{position}")
    agreed = row["expected_schema"]
    observed = row["observed_schema"]
    with _fields("delivery", "inconsistent outcomes, order or counts"):
        schema = None
        if agreed is not None:
            schema = SchemaResult(
                _outcome(agreed),
                tuple(Column(c["name"], c["type"]) for c in agreed["columns"]),
                agreed["order"],
                agreed["extra"],
                tuple(agreed["differences"]),
            )
        delivery = DeliveryResult(
            adapter=available["adapter"],
            adapter_version=available["adapter_version"],
            version=row["version"],
            statement=available["statement"],
            parameters=parameters,
            looked_at=datetime.fromisoformat(row["looked_at"]),
            availability=_outcome(available),
            found=tuple(
                Found(
                    item["location"],
                    item["size"],
                    None
                    if item["modified_at"] is None
                    else datetime.fromisoformat(item["modified_at"]),
                )
                for item in available["found"]
            ),
            readable=_outcome(row["readable"]),
            expected_schema=schema,
            observed_schema=None
            if observed is None
            else tuple(Column(c["name"], c["type"]) for c in observed),
            min_rows=row["rows"]["min_rows"],
            rows=_outcome(row["rows"]),
            observed_rows=row["rows"]["observed"],
        )
    if delivery.status.value != row["status"]:
        _invalid("delivery/status", "disagrees with its expectations")
    return delivery


def _outcome(row: Mapping[str, Any]) -> Expectation:
    return Expectation(
        Status(row["status"]), row["message"], row["reason"], row["details"]
    )


def _source(run: Mapping[str, Any]) -> SourceInfo | None:
    if run["taken_at"] is None:
        if any(run[key] is not None for key in _SOURCE_FIELDS) or run["source_details"]:
            _invalid("run", "source metadata needs a read-completion time")
        return None
    values = {key: run[key] for key in _SOURCE_FIELDS}
    for key in ("taken_at", "data_as_of", "modified_at"):
        values[key] = (
            datetime.fromisoformat(values[key]) if values[key] is not None else None
        )
    values["details"] = run["source_details"]
    values["name"] = values.pop("source")
    values["kind"] = values.pop("source_kind")
    return SourceInfo(**values)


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
