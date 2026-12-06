# Sources

A source identifies the dataset a runtime will check. The runtime acquires and
holds the input for delivery and row checks. Choose a source that fits your
team's access and consistency requirements. Engine runtimes compute inside the
engine and transfer requested evidence.

## Source and runtime

Choose the source for the data your job already has.

| Source | Page | Runtime |
| --- | --- | --- |
| `qa.sources.InMemory` | [Data in memory](in-memory.md) | Polars |
| `qa.sources.File` | [Files](files.md) | Polars |
| `qa.sources.Folder` | [Folders](folders.md) | Polars |
| `qa.sources.Ckan` | [CKAN open-data portals](ckan.md) | Polars |
| `qa.sources.BigQuery` | [BigQuery tables](bigquery.md) | `BigQueryRuntime` |
| `qa.sources.SparkDataFrame` | [Spark DataFrames](spark.md) | `SparkRuntime` |
| `qa.sources.SQLServer` | [SQL Server tables](sqlserver.md) | `SQLServerRuntime` |
| `qa.sources.Trino` | [Trino tables and views](trino.md) | `TrinoRuntime` |
| `qa.sources.PostgreSQL` | [PostgreSQL tables](postgresql.md) | `PostgreSQLRuntime` |
| `qa.sources.MySQL` | [MySQL tables](mysql.md) | `MySQLRuntime` |
| `qa.sources.Snowflake` | [Snowflake tables](snowflake.md) | `SnowflakeRuntime` |

`File` and `Folder` use [S3](s3.md), [Google Cloud Storage](gcs.md) and
[SFTP](sftp.md) through a store; to read from another service, [add a storage
service](storage-services.md). `File`, `Folder` and CKAN use [format
readers](formats.md). Install the appropriate [engine
extra](../../README.md#checking-data-where-it-lives) for engine data.

## Column types

Declare the source with the Arrow types the consumer expects.

Use the observed schema to choose types for a
[delivery](../deliveries/schema.md#choose-the-types-to-write). A reader can expose a
different numeric width from another source of the same business data.

### JSON columns

A JSON column can contain the JSON value `null` or have no value at all. A
presence check distinguishes them. For a comparison inside JSON, expose a typed
field in a view.

```python
import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

events = qa.sources.InMemory(
    pa.table({
        "id": [1, 2, 3],
        "payload": pa.array(['{"plan": "pro"}', None, "null"], pa.json_()),
    }),
    name="events",
)
suite = qa.Suite(
    "events",
    dataset=events,
    checks=[qa.rules.NotNull("payload"), qa.rules.Unique("payload")],
)
result = qa.run(suite, runtime=PolarsRuntime())
for check in result.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Failing:  {check.failing}")
print(f"Error:  {result.checks[1].error.message}")
```

```text
not_null:payload
  Status:   failed
  Failing:  1
unique:payload
  Status:   error
  Failing:  None
Error:  Could not compute the check: payload is json, and Quollara does not yet compare JSON values. To check a field inside it, select the field as a column in a view, and check the view.
```

```python
print(f"Source kind:  {result.source.kind.value}")
names = [column.column_name for column in result.source.columns]
print(f"Columns:      {', '.join(names)}")
```

```text
Source kind:  in_memory
Columns:      id, payload
```

### Columns Quollara cannot read

An engine can expose an unsupported type in the observed schema. A check that
uses it returns ERROR, and other checks can still run. An expected schema that
names it cannot match it. SQL row capture omits unreadable columns and
identifies them in `left_out`. For source times, fingerprint coverage and
consistency, see [Results](../results.md#what-the-run-read).
