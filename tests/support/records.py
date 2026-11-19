"""A saved record with all four row outcomes, independent of its decoder."""

from typing import Any

from support.definitions import BETWEEN_VERSION, SUITE_VERSION, between_definition


def document() -> dict[str, Any]:
    """Returns a fresh, explicitly authored record for five orders."""
    return {
        "schema_version": 1,
        "run": {
            "run_id": "run-1",
            "suite": "orders",
            "suite_version": SUITE_VERSION,
            "dataset": "orders.csv",
            "where": None,
            "labels": {"pipeline": "daily_orders"},
            "slice": {},
            "slice_types": {},
            "status": "failed",
            "started_at": "2026-10-30T09:00:00.123456-04:00",
            "finished_at": "2026-10-30T09:00:01.123456-04:00",
            "rows_read": 5,
            "runtime": "polars",
            "quollara_version": "0.1.0",
            "source": "/orders.csv",
            "source_kind": "file",
            "taken_at": "2026-10-30T13:00:00.123456+00:00",
            "data_as_of": "2026-10-30T13:00:00.123456+00:00",
            "modified_at": None,
            "fingerprint_kind": "sha256",
            "fingerprint": "ab" * 32,
            "fingerprint_covers": "file",
            "consistency": "copy",
            "engine_version": None,
            "source_details": {"format": "csv", "encoding": "utf-8"},
            "error": None,
        },
        "delivery": None,
        "checks": [
            {
                "run_id": "run-1",
                "position": 0,
                "check_id": "between:quantity",
                "rule_type": "between",
                "check_version": BETWEEN_VERSION,
                "description": "Order quantities are in range",
                "statement": "quantity is between 1 and 100",
                "columns": ["quantity"],
                "severity": "error",
                "status": "failed",
                "unit": "share",
                "applies_to": 5,
                "passing": 1,
                "failing": 1,
                "skipped": 1,
                "invalid": 2,
                "missing_columns": ["quantity"],
                "invalid_columns": ["quantity"],
                "observed": "0.25",
                "observed_type": "float",
                "required_minimum": "1.0",
                "required_minimum_type": "float",
                "required_maximum": None,
                "required_maximum_type": None,
                "message": "1 of 2 values is outside the required range",
                "error": None,
            }
        ],
        "warnings": [
            {
                "run_id": "run-1",
                "position": 0,
                "step": "read",
                "type": "invalid_data",
                "raised_by": "File",
                "cause": None,
                "engine_code": None,
                "message": "2 of 5 values in quantity are not a valid int64.",
                "details": {
                    "column": "quantity",
                    "invalid": 2,
                    "values": 5,
                    "expected": "a valid int64",
                },
            }
        ],
        # Polars runs in the process: there is no engine to give IDs.
        "engine_jobs": [],
        "definitions": [between_definition()],
    }
