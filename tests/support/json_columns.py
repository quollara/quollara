"""JSON columns and columns Quollara cannot read, checked alike on every engine.

Each engine's live tests make a table with an ``id`` (a whole number), a JSON
``payload`` and a ``shape`` of a type Quollara cannot read, holding the
rows below, and pass it here.
"""

from __future__ import annotations

import json
from typing import Any

import pyarrow as pa

import quollara as qa
from quollara.core.dataset import Dataset
from quollara.core.runtime import Runtime

PAYLOADS: list[str | None] = ['{"b": 1, "a": 2}', None, "null"]
"""The payloads of ids 1, 2 and 3: an object, no value, and JSON's null."""


def check_json(dataset: Dataset, runtime: Runtime) -> None:
    """A JSON column has the type json, is tested for missing values, is
    never compared, and comes back as JSON text in failing rows."""
    suite = qa.Suite(
        "events",
        dataset=dataset,
        checks=[
            qa.rules.NotNull("payload"),
            qa.rules.Unique("payload"),
            qa.rules.Between("id", 2, None),
        ],
        delivery=qa.Delivery(
            availability=qa.delivery.Table(),
            expected_schema=qa.Schema(
                [("payload", pa.json_())], order="any", extra="allow"
            ),
        ),
    )
    failures = qa.FailingRows()

    result = qa.run(suite, runtime=runtime, failing_rows=failures)

    assert result.delivery is not None
    assert result.delivery.status is qa.Status.PASSED
    missing, unique, first = result.checks
    # JSON's null is a value: only the row with no value is missing.
    assert (missing.status, missing.failing) == (qa.Status.FAILED, 1)
    assert unique.status is qa.Status.ERROR
    assert unique.error is not None
    assert "payload is json, and Quollara does not yet compare JSON values" in (
        unique.error.message
    )
    assert first.status is qa.Status.FAILED
    rows = failures.for_check(first)
    assert rows.schema.field("payload").type == pa.json_()
    [payload] = rows.column("payload").to_pylist()
    # Each engine writes JSON its own way; the value is the same.
    assert isinstance(payload, str)
    assert json.loads(payload) == {"a": 2, "b": 1}
    assert result.source is not None
    assert ("payload", "json") in _columns(result)


def check_unreadable(dataset: Dataset, runtime: Runtime, engine_type: str) -> None:
    """A column Quollara cannot read matches no expected type, is named by
    its engine's type, and is left out of failing rows, saying why."""
    schema = qa.Schema([("shape", pa.string())], order="any", extra="allow")
    delivered = qa.run(
        qa.Suite(
            "shapes",
            dataset=dataset,
            checks=[qa.rules.NotNull("id")],
            delivery=qa.Delivery(
                availability=qa.delivery.Table(), expected_schema=schema
            ),
        ),
        runtime=runtime,
    )
    failures = qa.FailingRows()

    result = qa.run(
        qa.Suite("shapes", dataset=dataset, checks=[qa.rules.Between("id", 2, None)]),
        runtime=runtime,
        failing_rows=failures,
    )

    assert delivered.delivery is not None
    assert delivered.delivery.expected_schema is not None
    assert delivered.delivery.expected_schema.message == (
        f"shape is {engine_type}, which Quollara cannot read exactly, not string"
    )
    assert ("shape", f"unsupported: {engine_type}") in _columns(delivered)
    assert result.status is qa.Status.FAILED
    assert "shape" not in failures.all().column_names
    assert failures.all().column("id").to_pylist() == [1]
    assert engine_type in failures.left_out["shape"]


def _columns(result: Any) -> list[tuple[str, str]]:
    return [(c.column_name, c.data_type) for c in result.source.columns]
