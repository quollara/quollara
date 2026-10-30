"""Explicit definition fixtures, independent of declaration encoding."""

from typing import Any

from quollara.core.definition import CheckDefinition

BETWEEN_VERSION = "dd032c16edba7696a47ea85d4c6e3793f8f5759ec19926184f991cd3ea5e2d05"
SUITE_VERSION = "92e4b5031d81eb6383d6680362d5c17f83096710bafaf157a6bff45d98856919"


def between_definition() -> dict[str, Any]:
    """The format-1 declaration of quantity between integer bounds 1 and 100."""

    def node(tag: str, **fields: Any) -> dict[str, Any]:
        return {"type": "ir", "node": tag, "fields": fields}

    column = node("Col", name={"type": "string", "value": "quantity"})
    low = {"type": "integer", "value": "1"}
    high = {"type": "integer", "value": "100"}
    failure = node(
        "Not",
        operand=node(
            "Between",
            operand=column,
            low=node("Lit", value=low),
            high=node("Lit", value=high),
        ),
    )
    return {
        "check_version": BETWEEN_VERSION,
        "rule_type": "between",
        "revision": 1,
        "definition": {
            "format": 1,
            "ir_revision": 1,
            "fields": {
                "column": {"type": "string", "value": "quantity"},
                "low": low,
                "high": high,
            },
            "computes": {
                "failing": node("CountWhere", predicate=failure),
                "invalid": node("CountInvalid"),
                "maximum": node("Maximum", operand=column),
                "minimum": node("Minimum", operand=column),
                "rows": node("RowCount"),
                "values": node("Count", operand=column),
            },
            "failing_rows": failure,
        },
    }


RESULT_BODY = (
    '{"computes":{"rows":{"fields":{},"node":"RowCount","type":"ir"}},'
    '"failing_rows":{"type":"null"},"fields":{},"format":1,"ir_revision":1}'
)


def result_definition(rule_type: str) -> CheckDefinition:
    """A minimal aggregate declaration for manually constructed result fixtures."""
    return CheckDefinition(rule_type, 1, RESULT_BODY)


def not_null_definition() -> dict[str, Any]:
    """The format-1 declaration requiring a quantity on every row."""
    failure = {
        "type": "ir",
        "node": "IsNull",
        "fields": {
            "operand": {
                "type": "ir",
                "node": "Col",
                "fields": {
                    "name": {"type": "string", "value": "quantity"},
                },
            },
        },
    }
    return {
        "check_version": (
            "1883a5fd38a27bc57a4cc7d950d6eaff2bd72eaec1b0a674b711e8dcef3594a8"
        ),
        "rule_type": "not_null",
        "revision": 1,
        "definition": {
            "format": 1,
            "ir_revision": 1,
            "fields": {"column": {"type": "string", "value": "quantity"}},
            "computes": {
                "rows": {"type": "ir", "node": "RowCount", "fields": {}},
                "missing": {
                    "type": "ir",
                    "node": "CountWhere",
                    "fields": {"predicate": failure},
                },
                "invalid": {"type": "ir", "node": "CountInvalid", "fields": {}},
            },
            "failing_rows": failure,
        },
    }
