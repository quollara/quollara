# SQL Server tables

`qa.sources.SQLServer` checks tables in SQL Server 2019 or 2022 inside the
database, with `SQLServerRuntime`. Install `quollara[sqlserver]`.

<!-- skip: needs a configured SQL Server and input table -->
```python
import os

import quollara as qa
from quollara.runtimes.sqlserver import SQLServerRuntime

source = qa.sources.SQLServer(
    connection_string=os.environ["QUOLLARA_SQLSERVER_CONNECTION_STRING"],
)
suite = qa.Suite(
    "orders",
    dataset=source.table("orders", schema="dbo", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
result = qa.run(
    suite,
    runtime=SQLServerRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

## Connecting

Give a connection string for Microsoft's `mssql-python` driver that selects
the database, such as
`Server=tcp:sql.example.com,1433;Database=warehouse;UID=reader;PWD=...;Encrypt=yes;TrustServerCertificate=no`,
and keep credentials out of your code. The driver's
[installation instructions](https://learn.microsoft.com/en-us/sql/connect/python/mssql-python/installation)
list the system libraries it needs. Instead of a connection string, you can
pass `connect=`, a function that returns a new connection for each read, which
Quollara then owns and closes. `timeout=` defaults to 60 seconds for the login
and for each statement; a `connect=` function controls its own login timeout.

## What a run reads

The database must have `ALLOW_SNAPSHOT_ISOLATION ON`, which its administrator
sets. The reader needs permission to select from the table and to see its
columns.

Each run holds one snapshot transaction, from reading the table's columns
until its checks and any failing rows are done. Checks and failing rows come
from the table itself, as it was when the transaction began, and nothing is
copied. Other sessions keep writing without being blocked, while `tempdb`
holds the earlier versions of the rows they change until the run ends. If an
error ends the transaction, or the table's columns change during the run, the
run fails rather than read outside its snapshot. Quollara never changes the
table. The record's consistency is `transaction`; SQL Server gives no data
time or fingerprint, so the record keeps when the read completed.

Only results and the failing rows you ask for reach Python. Files and data in
memory cannot run on `SQLServerRuntime`. Use a unique `order_by` key to get
the same failing rows on every run; without one, rows are identified within
the run only.

## Types and expressions

Column types come from the table's declared schema, including for an empty
table and a column with only missing values. A column of a type Quollara
cannot read exactly, such as `xml`, `sql_variant` or SQL Server 2025's
`json`, is [one Quollara cannot read](README.md#columns-quollara-cannot-read):
the checks that read it are an `ERROR` that names the type, while the other
checks run. Text is compared exactly, by its
Unicode characters, whatever the database's rules for case, accents and
trailing spaces.

The runtime computes missing values, comparisons, sets, ranges, conditions,
duplicates, addition, text length, strict dates, counts, distinct counts,
extremes and means. Regular expressions, nested values and values with a time
zone are not supported. `datetime2` and `time` are supported up to six
fractional digits. Legacy `datetime`, `datetimeoffset`, seven fractional
digits, XML, spatial and variant types are not.

What the runtime cannot compute is an `ERROR` for the checks that need it,
while the others run; it never falls back to SQL Server's own meaning, or to
computing in Python. A result too large for its type is an error too. A
failing row with an unsupported type, or text that is not valid Unicode,
cannot be transferred, and the run says so while the checks keep their
results.
