"""Capture executable rule declarations as immutable, non-executable metadata."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any, NoReturn

from quollara.core import _canonical, ir
from quollara.core.definition import CheckDefinition
from quollara.core.errors import ErrorType, SuiteDefinitionError

if TYPE_CHECKING:
    from quollara.core.rule import Rule

MAX_REVISION = 2**63 - 1


def record(rule: Rule) -> CheckDefinition:
    """Records a pure rule declaration with its reproducible version.

    Args:
        rule: A frozen dataclass rule with a concrete semantic revision.

    Returns:
        Immutable definition metadata with a full check version.

    Raises:
        SuiteDefinitionError: If a revision, field, or expression cannot be
            recorded. Messages name declaration paths, never their values.
    """
    if any("versioned" in base.__dict__ for base in type(rule).__mro__):
        _refuse("versioned", "remove this flag; every rule needs a recorded definition")
    revision = type(rule).__dict__.get("revision")
    if type(revision) is not int or not 1 <= revision <= MAX_REVISION:
        _refuse("revision", "declare a positive Int64 on the concrete rule class")
    if type(rule.rule_type) is not str or not rule.rule_type:
        _refuse("rule_type", "must be a nonempty string")
    try:
        declared = dataclasses.fields(rule)
        names = {field.name for field in declared}
        if names & {"revision", "rule_type"}:
            _refuse("fields", "rule_type and revision must be ClassVars")
        slots: set[str] = set()
        for base in type(rule).__mro__:
            declared_slots = base.__dict__.get("__slots__", ())
            slots.update(
                (declared_slots,) if isinstance(declared_slots, str) else declared_slots
            )
        if (set(vars(rule)) | slots) - names - {"__dict__", "__weakref__"}:
            _refuse("fields", "state outside dataclass fields cannot be recorded")
        fields = {}
        for field in declared:
            if field.name in ("name", "description"):
                continue
            value = _field(field, getattr(rule, field.name))
            default = field.default
            factory = field.default_factory
            if default is dataclasses.MISSING:
                for kind in (list, tuple, dict, set, frozenset):
                    if factory is kind:
                        default = kind()
                        break
            if default is not dataclasses.MISSING and value == _field(field, default):
                continue
            fields[field.name] = value
        body = {
            "format": 1,
            "ir_revision": ir.REVISION,
            "fields": fields,
            "computes": {
                name: _canonical.encode(metric, f"metrics[{position}]")
                for position, (name, metric) in enumerate(rule.metrics().items())
            },
            "failing_rows": _canonical.encode(rule.failing_rows(), "failing_rows"),
        }
        return CheckDefinition(rule.rule_type, revision, _canonical.dumps(body))
    except SuiteDefinitionError:
        raise
    except Exception as exc:
        raise SuiteDefinitionError(
            "The check definition could not be recorded; use supported plain "
            "Python values or IR.",
            error_type=ErrorType.INVALID_DEFINITION,
        ) from exc


def _field(field: dataclasses.Field[Any], value: object) -> Any:
    result = _canonical.encode(value, f"fields.{field.name}")
    if field.metadata.get("unordered", False):
        if type(value) not in (list, tuple, set, frozenset):
            _refuse(f"fields.{field.name}", "an unordered field must be a collection")
        result["items"].sort(key=_canonical.dumps)
    return result


def _refuse(path: str, reason: str) -> NoReturn:
    raise SuiteDefinitionError(
        f"{path}: {reason}; use supported plain Python values or IR.",
        error_type=ErrorType.INVALID_DEFINITION,
    )
