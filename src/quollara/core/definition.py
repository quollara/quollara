"""Immutable check definitions and their identities, without executing checks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


@cache
def _validator() -> Draft202012Validator:
    resource = files("quollara.core").joinpath("schemas/run-record-10.schema.json")
    published = json.loads(resource.read_text(encoding="utf-8"))
    return Draft202012Validator(
        {
            **published["properties"]["definitions"]["items"],
            "$defs": published["$defs"],
        },
        format_checker=FormatChecker(),
    )


@dataclass(frozen=True, slots=True)
class CheckDefinition:
    """A recorded declaration, never an executable rule.

    Attributes:
        rule_type: Stable name of the rule family.
        revision: Author-declared decision revision, a positive Int64.
        body: Canonical JSON text holding fields, expressions, and IR revision.

    Raises:
        ValueError: If the declaration is not a supported, canonical definition.
            Rejected values are never quoted.
    """

    rule_type: str
    revision: int
    body: str

    def __post_init__(self) -> None:
        """Validates a definition without importing or executing its rule."""
        try:
            payload = self._payload()
            if type(self.revision) is not int:
                raise ValueError
            if _dumps(payload["definition"]) != self.body:
                raise ValueError
            _dumps(payload).encode("utf-8")
            if not _validator().is_valid(self.to_dict()):
                raise ValueError
        except (ValueError, TypeError, OverflowError, RecursionError):
            raise ValueError("Invalid check definition.") from None

    def _payload(self) -> dict[str, Any]:
        return {
            "rule_type": self.rule_type,
            "revision": self.revision,
            "definition": json.loads(self.body),
        }

    @property
    def check_version(self) -> str:
        """The full SHA-256 of the declaration, including its semantic revisions."""
        return _digest(self._payload())

    def to_dict(self) -> dict[str, Any]:
        """Returns independent JSON values; editing them cannot change this value."""
        payload = self._payload()
        return {"check_version": _digest(payload), **payload}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> CheckDefinition:
        """Reads a definition and verifies its claimed version.

        Args:
            value: A decoded definition row from a saved record.

        Returns:
            Immutable metadata, without reconstructing a rule object.

        Raises:
            ValueError: If the row is malformed or its version disagrees.
        """
        try:
            if not _validator().is_valid(value):
                raise ValueError
            result = cls(
                value["rule_type"],
                value["revision"],
                _dumps(value["definition"]),
            )
            if result.check_version != value["check_version"]:
                raise ValueError
            return result
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ValueError("Invalid check definition or version.") from None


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


def _dumps(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(_dumps(value).encode("utf-8")).hexdigest()
