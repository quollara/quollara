"""Immutable check definitions and their identities, without executing checks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

MAX_REVISION = 2**63 - 1
"""The largest revision: a signed 64-bit integer, so tables keep it exactly."""

_BODY_KEYS = frozenset({"ir_revision", "fields", "computes", "failing_rows"})
_ROW_KEYS = frozenset({"check_version", "rule_type", "revision", "definition"})


@dataclass(frozen=True, slots=True)
class CheckDefinition:
    """A recorded declaration, never an executable rule.

    Two definitions are equal when their versions are, whatever the order
    of the keys in their bodies.

    Attributes:
        rule_type: Stable name of the rule family, such as ``"between"``.
        revision: The rule class's revision, from 1 to ``MAX_REVISION``.
        body: The definition as compact JSON text: an object with
            ``fields``, ``computes``, ``failing_rows`` and ``ir_revision``,
            and ``missing`` when a column it reads has its own meaning of
            missing, without spaces, its keys in the order they read best.
        check_version: The full SHA-256 of the rule type, revision and body,
            written with sorted keys, so it does not depend on their order.

    Raises:
        ValueError: If a field does not have that form. Its value is never
            quoted.
    """

    rule_type: str
    revision: int
    body: str = field(compare=False)
    check_version: str = field(init=False)

    def __post_init__(self) -> None:
        """Checks the form of the definition and computes its version."""
        if type(self.rule_type) is not str or not self.rule_type:
            raise ValueError("a check definition's rule_type must be non-empty text")
        if type(self.revision) is not int or not 1 <= self.revision <= MAX_REVISION:
            raise ValueError(
                f"a check definition's revision must be from 1 to {MAX_REVISION}"
            )
        try:
            body = json.loads(self.body)
        except (TypeError, ValueError, RecursionError):
            raise ValueError("a check definition's body must be JSON text") from None
        if not (
            isinstance(body, dict)
            and _BODY_KEYS <= body.keys() <= _BODY_KEYS | {"missing"}
            and isinstance(body.get("missing", {}), dict)
            and type(body["ir_revision"]) is int
            and body["ir_revision"] >= 1
            and isinstance(body["fields"], dict)
            and isinstance(body["computes"], dict)
            and (body["failing_rows"] is None or isinstance(body["failing_rows"], dict))
        ):
            raise ValueError(
                "a check definition's body must hold ir_revision, fields, "
                "computes and failing_rows"
            )
        try:
            compact = compact_json(body)
        except ValueError:
            raise ValueError("a check definition's body must be strict JSON") from None
        if compact != self.body:
            raise ValueError("a check definition's body must be compact JSON text")
        try:
            version = _digest(self._payload(body))
        except UnicodeError:
            raise ValueError("a check definition must be valid Unicode") from None
        object.__setattr__(self, "check_version", version)

    def _payload(self, body: Any) -> dict[str, Any]:
        return {
            "rule_type": self.rule_type,
            "revision": self.revision,
            "definition": body,
        }

    def to_dict(self) -> dict[str, Any]:
        """Returns independent JSON values; editing them cannot change this value."""
        return {
            "check_version": self.check_version,
            **self._payload(json.loads(self.body)),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> CheckDefinition:
        """Reads a saved definition, and checks it against its version.

        Args:
            value: A decoded definition row from a saved record.

        Returns:
            Immutable metadata, without reconstructing a rule object.

        Raises:
            ValueError: If the row is malformed, or its ``check_version`` is
                not the hash of the rest.
        """
        try:
            if set(value) != _ROW_KEYS:
                raise ValueError
            result = cls(
                value["rule_type"],
                value["revision"],
                compact_json(value["definition"]),
            )
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ValueError("Invalid check definition.") from None
        if result.check_version != value.get("check_version"):
            raise ValueError("A check definition does not match its check_version.")
        return result


def suite_version(pairs: Iterable[tuple[str, str]]) -> str:
    """Hashes sorted full check-ID/version pairs, including an empty collection.

    Raises:
        ValueError: If a check lacks a full lowercase SHA-256 version.
    """
    ordered = sorted(pairs)
    if any(
        not isinstance(version, str)
        or len(version) != 64
        or any(char not in "0123456789abcdef" for char in version)
        for _, version in ordered
    ):
        raise ValueError("Every check needs a full SHA-256 version.")
    return _digest(ordered)


def compact_json(value: Any) -> str:
    """Returns JSON text without spaces, keeping the order of the keys.

    Raises:
        ValueError: If the value holds a NaN or an infinity.
        TypeError: If the value is not made of JSON types.
    """
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def canonical_json(value: Any) -> str:
    """Returns JSON text with sorted keys and no spaces, the form that is hashed.

    Raises:
        ValueError: If the value holds a NaN or an infinity.
        TypeError: If the value is not made of JSON types.
    """
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
