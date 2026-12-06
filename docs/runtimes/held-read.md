# How a run holds its read

<!-- live -->

A run reads its data once and holds that read until it ends. Every step of
the run uses the same read: the delivery steps, every check, and the failing
rows it loads. When the run ends, it removes what it created to hold the
read.

Data changes while a run works. A warehouse table takes new rows, and a
producer overwrites a file. If each check read the data again, two checks
could see different rows, and the failing rows could be rows that no check
saw. A held read keeps the checks consistent with each other, and the record
says exactly which data they checked.

## See how a run held its read

The result says how the run held its read, when its data is from, and what
identifies the data. Here the same orders are checked in memory and in a
file.

```python
from pathlib import Path

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

Path("orders.csv").write_text(
    "order_id,quantity\n1,5\n2,2\n3,250\n",
    encoding="utf-8",
)
sources = [
    qa.sources.InMemory(
        {"order_id": [1, 2, 3], "quantity": [5, 2, 250]},
        name="orders",
    ),
    qa.sources.File("orders.csv"),
]
for source in sources:
    suite = qa.Suite(
        "orders",
        dataset=source,
        checks=[qa.rules.Unique("order_id")],
    )
    read = qa.run(suite, runtime=PolarsRuntime()).source
    print(f"Source:         {Path(read.name).name}")
    print(f"  Held as:      {read.consistency.value}")
    print(f"  Data as of:   {read.data_as_of.isoformat()}")
    print(f"  Fingerprint:  {read.fingerprint_kind} {read.fingerprint}")
```

```text
Source:         in-memory dict
  Held as:      shared_memory
  Data as of:   2026-12-06T23:21:35.556752+00:00
  Fingerprint:  None None
Source:         orders.csv
  Held as:      copy
  Data as of:   2026-12-06T23:21:35.562761+00:00
  Fingerprint:  sha256 ff643607240669a1f24b9716f80908c5b472767c05ca0b16096726efc6ef4bc0
```

Data in memory is shared with your code, so the run has nothing of its own
to identify it by: do not change it while the run works. A file is copied,
and its SHA-256 identifies the bytes that the run checked.

## How each source holds a read

The value of `result.source.consistency` names how the run held its read.
It describes the method, and is not a ranking: each method has its own
limits, given here and on the page of each source.

| Source | Held as | What it means |
| --- | --- | --- |
| [In memory](../sources/in-memory.md) | `shared_memory` | The run uses your table as it is. Do not change it during the run. There is no fingerprint. |
| [Files](../sources/files.md), [Folders](../sources/folders.md) | `copy` | The run copies the bytes, then reads the copy. SHA-256 identifies them. |
| [CKAN](../sources/ckan.md) | `row_count_checked` or `copy` | A datastore read compares the row count before and after the download; a replacement with the same count is not found. A file resource is copied. |
| [BigQuery](../sources/bigquery.md), [Snowflake](../sources/snowflake.md) | `time_travel` | The run reads the table as it was at one time. Snowflake needs Time Travel retention of at least one day. |
| [PostgreSQL](../sources/postgresql.md), [MySQL](../sources/mysql.md), [SQL Server](../sources/sqlserver.md) | `transaction` | One transaction holds the rows through the checks and the failing rows. SQL Server needs snapshot isolation. |
| [Trino](../sources/trino.md) | `table_version` or `working_copy` | An Iceberg or Delta Lake table is read at one version. Another relation is copied to a working schema that you name. |
| [Spark](../sources/spark.md) | `checkpoint` | The run checkpoints the DataFrame. The reader of the DataFrame decides what is consistent while the checkpoint is made. |

A source that cannot say how it holds its read records `unknown`.

## What the run removes

The run removes the copies, tables and checkpoints that it created, also
when a check fails or the run has an error. If the process stops before the
run ends, a Trino working copy can be left as a table named
`_quollara_read_*`, for an administrator to remove.

See [What the run read](../results.md#what-the-run-read) for the evidence of
the source that the result keeps.
