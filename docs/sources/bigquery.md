# BigQuery tables

`qa.sources.BigQuery` checks native BigQuery tables inside BigQuery, with
`BigQueryRuntime`. The table is never downloaded: the checks run as queries,
and only their results, and any failing rows you ask for, come back.

Install the client libraries with `uv add 'quollara[bigquery]'`. For local
access from Python, set up Application Default Credentials with
`gcloud auth application-default login`.

<!-- skip: needs Google Cloud credentials and the network -->
```python
import quollara as qa
from quollara.runtimes.bigquery import BigQueryRuntime

words = qa.sources.BigQuery(
    project="your-execution-project",
    location="US",
    maximum_bytes_billed=50 * 1024**2,
).table(
    "bigquery-public-data.samples.shakespeare",
    order_by=["corpus", "word"],
)
suite = qa.Suite(
    "words",
    dataset=words,
    checks=[qa.rules.NotNull("word"), qa.rules.Unique("word")],
)
failures = qa.FailingRows(limit=5)
result = qa.run(suite, runtime=BigQueryRuntime(), failing_rows=failures)
```

## What a run reads

The source takes fully qualified native tables. Files, views and external
tables are not supported, and Quollara uploads nothing.

Every query of a run reads the table as it was at one server time, through
BigQuery's time travel, so the run copies nothing and later writes do not
change it. The source verifies that the table's metadata did not change while
it took that time. The record's data time is that server time, its
consistency `time_travel`, and its fingerprint the `etag` of the table's
metadata, which identifies the metadata, not the rows.

A suite's `where=` is applied as the table is read, so BigQuery prunes the
partitions it rules out, and a table that requires a partition filter can be
checked with one. Without one, the run stops while reading, before any query,
and names the column to filter on.

## Cost

A run sends one job to read the server's time, one for all its checks,
whatever their conditions, and one to transfer failing rows when the run asks
for them. Each job bills the columns it reads: the checks read the columns
they use, and the transfer reads every column of the rows it returns.

`maximum_bytes_billed` caps each job, not the whole run, and defaults to one
GiB. A job over the cap is refused and bills nothing, and the run's error is
`limit_exceeded`, with the cap and the job's ID in its details. `timeout`
defaults to 60 seconds.

Jobs run in the project and location you configure. You can pass your own
BigQuery client as `client=`, which Quollara does not close; otherwise the
source owns its client and finds credentials in the environment when it
reads.

## Types and expressions

Rules, conditions, results and failing rows work as with Polars, and the
runtime computes the same meaning for missing values, NaN, exact arithmetic
and the accuracy of a mean. Declared decimal precision and scale are kept.
`JSON` is read as [JSON](README.md#json-columns). Unparameterized
BIGNUMERIC, GEOGRAPHY and INTERVAL have no exact equivalent in this release:
they are [types Quollara cannot read](README.md#columns-quollara-cannot-read),
so a check that uses one is an `ERROR`, the other checks run, and failing
rows leave such a column out.

## Failing rows

`order_by` names the columns that order the failing rows. Choose a unique key
to get the same rows in the same order on every run; without one, the order is
stable only within its run. Identical rows stay separate, and a row that fails
several checks is captured once, with every check it failed. The limit applies
per check, while the counts always describe every row the check applies to.
`limit=None` brings every failing row into your Python process, so set a limit
for large tables.

Failing rows are transferred before the run releases its read. If the
transfer fails, or releasing does, the run is `ERROR` and `result.error` says
which, while the checks keep their results.
