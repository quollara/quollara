"""Run results built by hand, for tests of code that receives one."""

from datetime import UTC, datetime, timedelta

from quollara.core.result import RunResult, SnapshotInfo

STARTED = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


def a_run(run_id: str = "run-1", *, snapshot: SnapshotInfo | None = None) -> RunResult:
    """Returns the result of a run with no checks, as destinations receive it."""
    return RunResult(
        run_id=run_id,
        suite="orders",
        dataset="orders.csv",
        runtime="polars",
        quollara_version="0.1.0",
        started_at=STARTED,
        finished_at=STARTED + timedelta(seconds=1),
        row_count=2,
        checks=(),
        snapshot=snapshot,
    )
