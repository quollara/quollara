"""Check definitions written by hand, independently of the code that records them."""

import hashlib
import json
from typing import Any

from quollara.core.definition import CheckDefinition


def version_of(rule_type: str, revision: int, definition: dict[str, Any]) -> str:
    """The SHA-256 of a definition, computed here with the standard library."""
    payload = {"rule_type": rule_type, "revision": revision, "definition": definition}
    text = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def between_definition(high: int = 100) -> dict[str, Any]:
    """The definition of ``Between("quantity", 1, high)``, as a reader sees it."""
    column = {"node": "col", "name": "quantity"}
    failure = {
        "node": "not",
        "operand": {
            "node": "between",
            "operand": column,
            "low": {"node": "lit", "value": 1},
            "high": {"node": "lit", "value": high},
        },
    }
    # The range is of the numbers alone; a NaN counted as a value is counted.
    numbers = {**column, "missing": {"nan": True, "empty": False, "values": []}}
    nan = {
        "node": "and",
        "left": {"node": "is_null", "operand": column, "nan_is_missing": True},
        "right": {"node": "not", "operand": {"node": "is_null", "operand": column}},
    }
    definition = {
        "ir_revision": 1,
        "fields": {"column": "quantity", "low": 1, "high": high},
        "computes": {
            "failing": {"node": "count_where", "predicate": failure},
            "invalid": {"node": "count_invalid"},
            "maximum": {"node": "maximum", "operand": numbers},
            "minimum": {"node": "minimum", "operand": numbers},
            "not_a_number": {
                "node": "count_where",
                "predicate": {"node": "and", "left": failure, "right": nan},
            },
            "rows": {"node": "row_count"},
            "values": {"node": "count", "operand": column},
        },
        "failing_rows": failure,
    }
    return {
        "check_version": version_of("between", 1, definition),
        "rule_type": "between",
        "revision": 1,
        "definition": definition,
    }


def not_null_definition() -> dict[str, Any]:
    """The definition of ``NotNull("quantity")``, as a reader sees it."""
    failure = {"node": "is_null", "operand": {"node": "col", "name": "quantity"}}
    definition = {
        "ir_revision": 1,
        "fields": {"column": "quantity"},
        "computes": {
            "rows": {"node": "row_count"},
            "missing": {"node": "count_where", "predicate": failure},
            "invalid": {"node": "count_invalid"},
        },
        "failing_rows": failure,
    }
    return {
        "check_version": version_of("not_null", 1, definition),
        "rule_type": "not_null",
        "revision": 1,
        "definition": definition,
    }


def suite_version_of(pairs: list[tuple[str, str]]) -> str:
    """The SHA-256 of sorted check IDs and versions, with the standard library."""
    text = json.dumps(sorted(pairs), separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


BETWEEN_VERSION = between_definition()["check_version"]
SUITE_VERSION = suite_version_of([("between:quantity", BETWEEN_VERSION)])

RESULT_BODY = (
    '{"computes":{"rows":{"node":"row_count"}},'
    '"failing_rows":null,"fields":{},"ir_revision":1}'
)


def result_definition(rule_type: str) -> CheckDefinition:
    """A minimal aggregate definition for results built by hand in tests."""
    return CheckDefinition(rule_type, 1, RESULT_BODY)
