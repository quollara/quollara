# SQL Server

SQLServer.table identifies a table for SQLServerRuntime. A snapshot transaction
holds its rows and columns through the checks and any capture. An orders feed
can keep accepting writes while the quality job reviews one read.

## Connection

Install `quollara[sqlserver]` and the system libraries for mssql-python. Ask
the administrator to enable `ALLOW_SNAPSHOT_ISOLATION` and grant read access
and metadata visibility.

## Table and checks

Select the input and run the checks with its matching runtime.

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

## Read evidence

Inspect `result.source` for the transaction and `result.checks` for individual
type errors. Choose a unique ordering key for comparable samples.

Use a connection string that selects the database or supply `connect=` to open
a fresh connection. The default login and statement timeouts are 60 seconds. A
supplied factory controls login. Quollara closes its connection during
clean-up. The transaction uses row versions from SQL Server. The record
includes `transaction` and read completion time. SQL Server supplies neither a
data time nor a row fingerprint.

## Types and expressions

Use the actual column names. Text comparison respects Unicode characters, case,
accents and trailing spaces. The adapter reads datetime2 and time to
microsecond precision. Legacy datetime, datetimeoffset, finer precision, XML,
spatial and variant types have no exact mapping. A check that uses an
unsupported type or regular expression returns ERROR. Checked integer or
decimal arithmetic can make a row invalid on overflow. SQL capture transfers
readable fields, omits unsupported columns and can replace invalid Unicode in a
text field with a missing value. Inspect `left_out` on the capture view for
affected columns. An aggregate or transfer error has its own error details.
