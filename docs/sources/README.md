# Sources

A source says where data lives. Creating one reads nothing, so you can define
suites where your scheduler imports them. Each run reads the source once, so a
run always checks the data as it is at that moment, and records what it read.

How the data is read depends on the runtime each run names. `PolarsRuntime()`
reads data in memory, files, folders and CKAN tables into a snapshot in your
process. The runtimes of BigQuery, Snowflake, SQL Server, Trino, PostgreSQL,
MySQL and Spark check their own tables inside the engine, without moving the
data; each needs its extra, as the [README](../../README.md#checking-data-where-it-lives) explains.

| Source | Page | Runtime |
| --- | --- | --- |
| `qa.sources.InMemory` | [Data in memory](in-memory.md) | Polars |
| `qa.sources.File` | [Files](files.md) | Polars |
| `qa.sources.Folder` | [Folders of files](folders.md) | Polars |
| `s3://`, `gs://`, `sftp://` locations | [Files in S3, Cloud Storage and on SFTP servers](stores.md) | Polars |
| `qa.sources.Ckan` | [CKAN open-data portals](ckan.md) | Polars |
| `qa.sources.BigQuery` | [BigQuery tables](bigquery.md) | `BigQueryRuntime` |
| `qa.sources.SparkDataFrame` | [Spark DataFrames](spark.md) | `SparkRuntime` |
| `qa.sources.SQLServer` | [SQL Server tables](sqlserver.md) | `SQLServerRuntime` |
| `qa.sources.Trino` | [Trino tables and views](trino.md) | `TrinoRuntime` |
| `qa.sources.PostgreSQL` | [PostgreSQL tables](postgresql.md) | `PostgreSQLRuntime` |
| `qa.sources.MySQL` | [MySQL tables](mysql.md) | `MySQLRuntime` |
| `qa.sources.Snowflake` | [Snowflake tables](snowflake.md) | `SnowflakeRuntime` |

Every source records, with each run, where the data came from, when it is as
of, how the read was held consistent, and a fingerprint of what was read
where one is available. [Results](../results.md#what-the-run-read) explains
those fields, and what each source can promise.

Files and CKAN resources share format readers, `qa.formats.Csv` and
`qa.formats.Parquet`, which say how the bytes become a table. A reader is
reusable, so one set of settings can serve several sources.

## Column types

Quollara names column types with [Arrow](https://arrow.apache.org/)'s types,
whatever the source. Each source reads its own types as Arrow types, and
each source's page lists the ones it reads exactly.
[Which types to write](../delivery.md#which-types-to-write) explains how to
use them in an expected schema.

### JSON columns

A JSON column, such as PostgreSQL's `json` and `jsonb`, BigQuery's `JSON` or
Snowflake's `VARIANT`, is read as JSON, Arrow's `pa.json_()`. A check can
find the rows where it is missing: a row with no value at all, since a JSON
`null` is a value. Quollara does not yet compare JSON values, because engines
do not agree on when two are equal, so a check that compares them, such as
`Unique` or `InSet`, is an `ERROR` that says so, and the other checks run.
Failing rows show the JSON as text, as the engine writes it.

```python
import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

events = qa.sources.InMemory(
    pa.table(
        {
            "id": [1, 2, 3],
            "payload": pa.array(['{"plan": "pro"}', None, "null"], pa.json_()),
        }
    ),
    name="events",
)
suite = qa.Suite(
    "events",
    dataset=events,
    checks=[qa.rules.NotNull("payload"), qa.rules.Unique("payload")],
)
result = qa.run(suite, runtime=PolarsRuntime())
for check in result.checks:
    print(check.check_id, check.status, check.failing)
print(result.checks[1].error.message)
```

```text
not_null:payload failed 1
unique:payload error None
Could not compute the check: payload is json, and Quollara does not yet compare JSON values. To check a field inside it, select the field as a column in a view, and check the view.
```

To check a field inside the JSON, such as `payload.plan`, select it as a
column of its own type in a view, and check the view.

### Columns Quollara cannot read

A column of a type Quollara cannot read exactly, such as a PostgreSQL array
or a BigQuery `GEOGRAPHY`, never stops a run. A check that reads it is an
`ERROR` that names the type, and the other checks run. An expected schema
never matches it, whatever type it names: the delivery fails with, for
example, `tags is int4[], which Quollara cannot read exactly, not string`.
The run records it as `unsupported:` and its type, such as
`unsupported: int4[]`. Failing rows leave it out, since it cannot be sent,
and `qa.FailingRows.left_out` names each column left out, with why.
