# Pipelines

A pipeline task runs a suite on the delivery its scheduler expects. The task
saves evidence before it applies the team's failure policy. A saved record
connects a retry to the original delivery and helps the operator find the job
that needs attention.

## Task outcome

Save the record before escalating the result.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

from pathlib import Path
import logging


def run_task(suite: qa.Suite, labels: dict[str, str]) -> qa.RunResult:
    """Runs a suite as a scheduled task: save the record, log, then escalate.

    Args:
        suite: The checks to run.
        labels: Values that link the run to its pipeline, such as a commit.

    Returns:
        The run's result, if every check passed.

    Raises:
        qa.ChecksFailedError: If a check failed, so the scheduler marks the
            task as failed after the record is saved.
    """
    result = qa.run(suite, runtime=PolarsRuntime(), labels=labels)
    Path(f"{result.run_id}.json").write_text(
        qa.report.to_json(result),
        encoding="utf-8",
    )
    logging.getLogger("quality").info("%s", qa.report.to_text(result))
    result.raise_for_failures()
    return result


orders = qa.sources.InMemory({"order_id": [1, 2, 3]})
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[qa.rules.Unique("order_id")],
)
result = run_task(suite, {"pipeline": "daily_orders", "commit": "a1b2c3d"})
print(f"Run status:  {result.status.value}")
print(f"Labels:      {result.labels}")
```

```text
Run status:  passed
Labels:      {'commit': 'a1b2c3d', 'pipeline': 'daily_orders'}
```

Choose durable storage for the task's records. A failed delivery, an error or a
failed error-severity check raises `ChecksFailedError`. A run with only
warning-severity violations has status WARNED and continues. The scheduler owns
deadlines, retries and downstream actions.

## Retry evidence

Reuse the scheduled date on a retry.

```python
from datetime import date

Path("prices_20261112.csv").write_text("price\n5\n", encoding="utf-8")
drops = qa.sources.Folder(
    ".",
    format="csv",
    layout=qa.layouts.Names("prices_{day:%Y%m%d}.csv"),
)
suite = qa.Suite(
    "prices",
    dataset=drops,
    checks=[qa.rules.NotNull("price")],
    delivery=qa.Delivery(
        availability=qa.delivery.FilePartition(day=date(2026, 11, 12))
    ),
)
first = run_task(suite, {"attempt": "1"})
retry = run_task(suite, {"attempt": "2"})
print(f"Different run IDs:  {first.run_id != retry.run_id}")
print(f"Same delivery key:  {first.delivery.key == retry.delivery.key}")
```

```text
Different run IDs:  True
Same delivery key:  True
```

Labels use nonempty text keys and text values. Reports and records expose them,
so use operational identifiers suitable for both. Join saved attempts to a
scheduler calendar in [Measure delivery SLOs](analysis.md).

## Engine jobs

Use `result.engine_jobs` or the record's engine jobs to look up work by step
and job ID. Entries can survive a later run error.

| Runtime | `job_id` | The run's ID on the engine's side |
| --- | --- | --- |
| BigQuery | each query job's ID | each job's label `quollara_run_id`, beside `application: quollara`, so `INFORMATION_SCHEMA.JOBS` finds a run's jobs and their cost |
| Trino | each query's ID | none, since the connection is yours: set `client_tags` on it |
| Spark | each job's ID, in the application named in `source_details` | the job tag `quollara-run-<run_id>`, added beside your own tags and job group while the run works |
| Snowflake | each query's ID, as `QUERY_HISTORY` shows it | none, since the connection is yours: set `QUERY_TAG` on it |
| SQL Server | none, since the driver gives no query ID | none |
| PostgreSQL, MySQL | none | none |
| Polars | none, since it runs in your process | none |
