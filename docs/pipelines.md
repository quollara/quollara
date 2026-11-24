# Pipelines

Quollara is a library that your scheduler calls; it does not schedule, retry
or distribute work. Define suites where your scheduler imports them, since a
source reads nothing until a run. Run the suite inside a task, write the
report to the task's log, and call `raise_for_failures()` so that a failure
fails the task. When a run should be retried, your scheduler retries it.

```python
import logging

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory({"order_id": [1, 2, 3]}, name="orders")
suite = qa.Suite("orders", dataset=orders, checks=[qa.rules.Unique("order_id")])

logger = logging.getLogger("orders")
labels = {"pipeline": "daily_orders", "commit": "a1b2c3d"}
result = qa.run(suite, runtime=PolarsRuntime(), labels=labels)
logger.info("%s", qa.report.to_text(result))
result.raise_for_failures()
```

Whatever collects the log, the report is plain text there. `show()` writes
color only to a terminal, and everywhere else the same text as `to_text()`,
with no padding at the ends of lines.

## Link a run to your pipeline

Labels say which pipeline run, job or commit a run was for:

```python
print(result.labels)
```

```text
{'commit': 'a1b2c3d', 'pipeline': 'daily_orders'}
```

Labels are text, by name, and Quollara gives no name a meaning. A name that is
empty, or a name or value that is not text, raises when `run()` is called,
before anything is read, and the error names the label but never its value.
The record keeps the labels, and reports show each as `Label pipeline` under
Run ID. Labels go wherever the record goes, so keep secrets and personal data
out of them.

## Link a run to the engine's work

`result.engine_jobs` lists each piece of work the engine ran for the run, as a
`qa.EngineJob`, in the order sent, with the step it was for: `read`,
`compute`, `load_failing_rows` or `clean_up`. Work sent by a read that failed
is kept too. To find the run of a job, query the `engine_jobs` table of the
[records](records.md#records-as-tables) by `job_id`. Reports leave engine jobs
out; the record has them.

| Runtime | `job_id` | The run's ID on the engine's side |
| --- | --- | --- |
| BigQuery | each query job's ID | each job's label `quollara_run_id`, beside `application: quollara`, so `INFORMATION_SCHEMA.JOBS` finds a run's jobs and their cost |
| Trino | each query's ID | none, since the connection is yours: set `client_tags` on it |
| Spark | each job's ID, in the application named in `source_details` | the job tag `quollara-run-<run_id>`, added beside your own tags and job group while the run works |
| Snowflake | none; the source records the statement that fixed the run's moment, as `statement` in `source_details` | none |
| SQL Server | none, since the driver gives no query ID | none |
| PostgreSQL, MySQL | none | none |
| Polars | none, since it runs in your process | none |
