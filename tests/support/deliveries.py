"""Delivery results built by hand, for tests of what records and reports hold."""

from __future__ import annotations

from datetime import UTC, date, datetime

from quollara.core.result import (
    Column,
    DeliveryResult,
    Expectation,
    Found,
    SchemaResult,
    Status,
)

LOOKED_AT = datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC)
VERSION = "a" * 64
PASSED = Expectation(Status.PASSED)
FOUND = Found(
    "/landing/holdings/file_date=2026-11-12/part-0.parquet",
    1_204,
    datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC),
)
COLUMNS = (Column("account_id", "string"), Column("quantity", "int64"))


def delivered(rows: int = 2_000) -> DeliveryResult:
    """A delivery that passed: there, readable, as agreed, with rows."""
    return DeliveryResult(
        adapter="file_partition",
        adapter_version="1",
        version=VERSION,
        statement="holdings has files where file_date is 2026-11-12",
        parameters={"file_date": date(2026, 11, 12)},
        looked_at=LOOKED_AT,
        availability=PASSED,
        found=(FOUND,),
        readable=PASSED,
        expected_schema=SchemaResult(PASSED, COLUMNS),
        observed_schema=COLUMNS,
        min_rows=1,
        rows=Expectation(Status.PASSED, f"holds {rows} rows; at least 1 row agreed"),
        observed_rows=rows,
    )


def not_there() -> DeliveryResult:
    """A delivery that is not there: every later expectation not run."""
    after = Expectation(Status.NOT_RUN, "the delivery is not there")
    return DeliveryResult(
        adapter="file_partition",
        adapter_version="1",
        version=VERSION,
        statement="holdings has files where file_date is 2026-11-12",
        parameters={"file_date": date(2026, 11, 12)},
        looked_at=LOOKED_AT,
        availability=Expectation(
            Status.FAILED,
            "no folder /landing/holdings/file_date=2026-11-12/",
            "folder_missing",
        ),
        readable=after,
        expected_schema=SchemaResult(after, COLUMNS),
        min_rows=1,
        rows=after,
    )
