"""Delivery results built by hand, for tests of what records and reports hold."""

from __future__ import annotations

from datetime import UTC, date, datetime

from quollara.core.reasons import StoppedBy
from quollara.core.result import (
    Column,
    Consistency,
    DeliveryDefinition,
    DeliveryResult,
    DeliveryStep,
    FingerprintCovers,
    FingerprintKind,
    SourceFile,
    SourceInfo,
    SourceKind,
    Status,
)

LOOKED_AT = datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC)
FOLDER = "/landing/holdings/file_date=2026-11-12/"
FILE = SourceFile(
    f"{FOLDER}part-0.parquet",
    1_204,
    datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC),
    "b" * 64,
)
COLUMNS = (Column("account_id", 1, "string"), Column("quantity", 2, "int64"))
DEFINITION = DeliveryDefinition(
    "file_partition", "1", 1, COLUMNS, order="exact", extra="fail"
)
STATED = {
    "availability": "holdings has files where file_date is 2026-11-12",
    "readable": "holdings can be read",
    "expected_schema": (
        "holdings has the columns account_id (string), quantity (int64), "
        "in this order, and no others"
    ),
    "rows": "holdings has at least 1 row",
}


def passed(step: str, message: str | None = None) -> DeliveryStep:
    """A step that passed."""
    return DeliveryStep(Status.PASSED, STATED[step], message)


def stopped(step: str, by: StoppedBy, message: str | None = None) -> DeliveryStep:
    """A step that was not decided, stopped by another step or the run."""
    return DeliveryStep(Status.NOT_RUN, STATED[step], message, stopped_by=by)


WRITTEN_AT = datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC)
"""When the passing delivery's files were last written."""
DATA_VERSION = "sha256:" + "c" * 64
"""The passing delivery's data version: its files' digest."""


def delivered(rows: int = 2_000) -> DeliveryResult:
    """A delivery that passed: there, readable, as expected, with rows."""
    return DeliveryResult(
        definition=DEFINITION,
        parameters={"file_date": date(2026, 11, 12)},
        looked_at=LOOKED_AT,
        availability=passed("availability"),
        readable=passed("readable"),
        expected_schema=passed("expected_schema"),
        rows=passed("rows", f"holds {rows} rows; at least 1 row expected"),
        observed_rows=rows,
        written_at=WRITTEN_AT,
        data_version=DATA_VERSION,
    )


def not_there() -> DeliveryResult:
    """A delivery that is not there: every later step not run."""
    problem = "the delivery is not there"
    return DeliveryResult(
        definition=DEFINITION,
        parameters={"file_date": date(2026, 11, 12)},
        looked_at=LOOKED_AT,
        availability=DeliveryStep(
            Status.FAILED,
            STATED["availability"],
            f"no folder {FOLDER}",
            reason="folder_missing",
        ),
        readable=stopped("readable", "availability", problem),
        expected_schema=stopped("expected_schema", "availability", problem),
        rows=stopped("rows", "availability", problem),
    )


def read_source(*files: SourceFile) -> SourceInfo:
    """The source of a delivery that was read: its files, and its columns."""
    return SourceInfo(
        name=FOLDER,
        kind=SourceKind.FILE,
        taken_at=LOOKED_AT,
        data_as_of=LOOKED_AT,
        fingerprint_kind=FingerprintKind.SHA256,
        fingerprint="c" * 64,
        fingerprint_covers=FingerprintCovers.FILES,
        consistency=Consistency.COPY,
        files=files or (FILE,),
        columns=COLUMNS,
    )


def looked_source(*files: SourceFile) -> SourceInfo:
    """The source of a delivery looked at but not read: where, and what was found."""
    return SourceInfo(name=FOLDER, kind=SourceKind.FILE, files=files)
