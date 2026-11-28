# BigQuery

BigQuery.table identifies a fully qualified native table for BigQueryRuntime. The adapter reads catalog metadata and pins queries to one server time.
Check a large table in place and use recorded job IDs to investigate usage.

## Connection

Install `quollara[bigquery]`. Configure Application Default Credentials, the execution project and the dataset location.

## Table and checks

Select the input and run the checks with its matching runtime.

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

## Read evidence

Inspect `result.engine_jobs` for job IDs and steps before looking up billed bytes in project history.

The adapter compares metadata around acquisition. The record identifies the server time, `time_travel` consistency and the table metadata etag when available.
Use native tables. For a table that requires partition filtering, declare a suite condition on the partitioning column or use `TablePartition`.

Set `maximum_bytes_billed` per job. The default is one GiB. The timeout defaults to 60 seconds.
A delivery count, query retries to isolate errors, or row transfer can add jobs. Inspect returned error details for the cap and available job information.
A client supplied with `client=` remains the caller's responsibility.

Choose a unique `order_by` key to reproduce limited samples on the same data. Counts cover the full check population.

## Types and expressions

Integer columns map to int64. Parameterized decimals retain their precision and scale.
JSON permits presence checks. Unparameterized BIGNUMERIC, GEOGRAPHY and INTERVAL appear as [unreadable columns](README.md#columns-quollara-cannot-read).
A check that needs one returns ERROR, and row capture omits the column.
