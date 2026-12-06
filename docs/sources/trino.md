# Trino

Trino.table identifies a table or view in a catalog and schema. TrinoRuntime
pins a table version where possible and otherwise uses a working copy. The
record identifies which read a team checked while new rows arrived.

## Connection

Install `quollara[trino]`. Supply a fresh autocommit connection with the
required authentication, TLS and network settings.

## Table and checks

Select the input and run the checks with its matching runtime.

<!-- skip: needs a configured Trino server -->
```python
from trino.dbapi import connect

import quollara as qa
from quollara.runtimes.trino import TrinoRuntime

source = qa.sources.Trino(
    connect=lambda: connect(
        host="trino.example.com",
        port=443,
        user="quality",
        http_scheme="https",
    ),
)
orders = source.table(
    "orders",
    catalog="lake",
    schema="sales",
    order_by=["order_id"],
)
result = qa.run(
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("order_id"),
            qa.rules.Between("amount", low=0),
        ],
    ),
    runtime=TrinoRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

## Read evidence

Inspect the consistency, fingerprint and query IDs in the result to distinguish
a pinned version from a working copy.

Iceberg and Delta Lake tables use `table_version` and record the snapshot ID or
version. Other relations, including views, need a working catalog and schema.
Set `working_catalog=` and `working_schema=` to an existing location with
create, select and drop permissions. The catalog must preserve all column
types. The adapter copies all columns and applies the suite selection to that
copy. Check-level selections and capture limits apply later. The source
determines consistency during copying. An interrupted process can leave a
`_quollara_read_*` table for an administrator to clean up after the run ends.

Quollara closes its connection. The default server-side query timeout is 60
seconds. Use a unique ordering key for repeatable samples.

## Types and expressions

The adapter reads integers, Boolean, real and double, varchar, binary, decimals
through precision 38, dates, and supported time and timestamp types through
microseconds. ROW and ARRAY can contain supported types. JSON permits presence
checks. CHAR, MAP, UUID, intervals, time with time zone and finer precisions
have no exact mapping. Checks that require these types return ERROR. Capture
omits unreadable fields. The integration tests use Trino 484.
