"""Record a rule's declaration as an immutable definition with its version."""

from __future__ import annotations

import dataclasses
from typing import Any, NoReturn

from quollara.core import _canonical, ir
from quollara.core.definition import (
    MAX_REVISION,
    CheckDefinition,
    canonical_json,
    compact_json,
)
from quollara.core.errors import ErrorType, SuiteDefinitionError
from quollara.core.missing import Kind, Missing
from quollara.core.rule import Rule, columns_read

_TRUSTED_FACTORIES = (list, tuple, dict, set, frozenset)
# Fields every rule has, such as severity, read best after the rule's own.
_SHARED = frozenset(field.name for field in dataclasses.fields(Rule))


def record(rule: Rule, missing: Missing | None = None) -> CheckDefinition:
    """Records a rule's declaration and its version.

    The definition holds the rule's fields, except ``name`` and
    ``description``, and those at their default; the IR its ``metrics()``
    and ``failing_rows()`` return; the rule's and the IR's revisions; and,
    for each column the check reads, its ``where=`` included, whose meaning
    of missing is not the default, what is missing in it.

    Args:
        rule: A frozen dataclass rule whose class declares its revision.
        missing: The suite's definition of missing; the default if None.

    Returns:
        The definition, with its full ``check_version``.

    Raises:
        SuiteDefinitionError: If the class declares no valid revision, or a
            field or expression holds a value that cannot be recorded. The
            message names the class or field, never a value.
    """
    cls = type(rule).__name__
    revision = type(rule).__dict__.get("revision")
    if revision is None:
        _refuse(
            f"{cls} declares no revision of its own. Add revision: "
            "ClassVar[int] = 1 to the class, and raise it when evaluate() changes."
        )
    if type(revision) is not int or not 1 <= revision <= MAX_REVISION:
        _refuse(f"{cls}'s revision must be a whole number from 1 to {MAX_REVISION}.")
    try:
        declared = dataclasses.fields(rule)
        names = {field.name for field in declared}
        if names & {"revision", "rule_type"}:
            _refuse(f"{cls}'s rule_type and revision must be ClassVars, not fields.")
        slots: set[str] = set()
        for base in type(rule).__mro__:
            declared_slots = base.__dict__.get("__slots__", ())
            slots.update(
                (declared_slots,) if isinstance(declared_slots, str) else declared_slots
            )
        held = set(getattr(rule, "__dict__", {})) | slots
        if held - names - {"__dict__", "__weakref__"}:
            _refuse(
                f"{cls} holds attributes outside its dataclass fields, which a "
                "check's definition cannot record. Declare them as fields."
            )
        fields = {}
        for field in sorted(declared, key=lambda field: field.name in _SHARED):
            if field.name in ("name", "description"):
                continue
            value = _field(field, getattr(rule, field.name))
            default = field.default
            if default is dataclasses.MISSING and field.default_factory in (
                _TRUSTED_FACTORIES
            ):
                default = field.default_factory()
            if default is not dataclasses.MISSING and value == _field(field, default):
                continue
            fields[field.name] = value
        metrics = rule.metrics()
        failing_rows = rule.failing_rows()
        body: dict[str, Any] = {
            "fields": fields,
            "computes": {
                name: _canonical.encode(metric, f"metrics()[{name!r}]")
                for name, metric in metrics.items()
            },
            "failing_rows": _canonical.encode(failing_rows, "failing_rows()"),
            "ir_revision": ir.REVISION,
        }
        # A marker on a column only where= reads changes which rows the
        # check applies to, so it is part of the check too.
        marked = _missing(missing or Missing(), columns_read(rule))
        if marked:
            body["missing"] = marked
        return CheckDefinition(rule.rule_type, revision, compact_json(body))
    except SuiteDefinitionError:
        raise
    except Exception as exc:
        raise SuiteDefinitionError(
            f"{cls}'s definition could not be recorded ({type(exc).__name__}).",
            error_type=ErrorType.INVALID_DEFINITION,
        ) from exc


def _field(field: dataclasses.Field[Any], value: object) -> Any:
    written = _canonical.encode(value, field.name)
    if field.metadata.get("unordered", False):
        if type(value) not in (list, tuple, set, frozenset):
            _refuse(f"{field.name} must be a list, tuple or set.")
        written = sorted(written, key=canonical_json)
    return written


def _refuse(message: str) -> NoReturn:
    raise SuiteDefinitionError(message, error_type=ErrorType.INVALID_DEFINITION)


def _missing(missing: Missing, names: tuple[str, ...]) -> dict[str, list[Any]]:
    """What is missing in each column a check reads, where it is not the default.

    A kind is ``{"kind": code}``; a value is written as the definition writes
    values, such as ``{"float": "0.5"}``.
    """
    return {
        name: [
            {"kind": marker.code}
            if isinstance(marker, Kind)
            else _canonical.encode(marker, f"missing[{name!r}]")
            for marker in missing.of_column(name)
        ]
        for name in names
        if missing.differs(name)
    }
