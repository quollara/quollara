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
            "error": None,
            "missing": {"kinds": ["not_a_number"], "columns": {}},
            "source_name": "/orders.csv",
            "source_kind": "file",
            "source_taken_at": "2026-10-30T13:00:00.123456+00:00",
            "source_data_as_of": "2026-10-30T13:00:00.123456+00:00",
            "source_modified_at": None,
            "source_fingerprint_kind": "sha256",
            "source_fingerprint": "ab" * 32,
            "source_fingerprint_covers": "file",
            "source_consistency": "copy",
            "source_details": {"format": "csv", "encoding": "utf-8"},
            "engine_version": None,
            "delivery_key": None,
            "delivery_version": None,
            "delivery_status": None,
            "delivery_looked_at": None,
            "delivery_rows": None,
            "delivery_written_at": None,
            "delivery_data_version": None,
            "delivery_parameters": None,
            "delivery_parameter_types": None,
        },
        "delivery_steps": [],
        "source_files": [
            {
                "run_id": "run-1",
                "location": "/orders.csv",
                "size": 120,
                "modified_at": "2026-10-30T12:58:00+00:00",
                "sha256": "ab" * 32,
            }
        ],
        "source_columns": [
            {
                "run_id": "run-1",
                "column_name": "order_id",
                "ordinal_position": 1,
                "data_type": "string",
            },
            {
                "run_id": "run-1",
                "column_name": "quantity",
                "ordinal_position": 2,
                "data_type": "int64",
            },
        ],
        "schema_mismatches": [],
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
                "stopped_by": None,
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
        "check_definitions": [between_definition()],
        "delivery_definition": None,
    }
