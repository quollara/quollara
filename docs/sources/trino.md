# Trino tables and views

`qa.sources.Trino` checks a table or view that your Trino server exposes,
inside Trino, with `TrinoRuntime`. Install `quollara[trino]`. Catalogs,
metastores, storage and loading data stay with your environment.

<!-- skip: needs a configured Trino server -->
```python
from trino.dbapi import connect

import quollara as qa
from quollara.runtimes.trino import TrinoRuntime

source = qa.sources.Trino(
    connect=lambda: connect(
        host="trino.example.com", port=443, user="quality", http_scheme="https"
    ),
)
orders = source.table("orders", catalog="lake", schema="sales", order_by=["order_id"])
result = qa.run(
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
    ),
    runtime=TrinoRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

`connect` must return a new autocommit connection for each read, which
Quollara closes. Set up authentication, TLS and HTTP timeouts there. The
source's `timeout` defaults to 60 seconds for each query.

## What a run reads

A table in an Iceberg or Delta Lake catalog is read in place. The run reads
its current version once and pins every query to it, so nothing is copied and
later writes do not change the run. The record's consistency is
`table_version`, and its fingerprint the pinned snapshot ID or version.

Any other relation, including a view or a table of another connector, has no
version to pin, so the run holds a copy instead. It makes the copy with
`CREATE TABLE AS SELECT` in a working location you name with
`working_catalog=` and `working_schema=`, and drops it afterwards. Both must
already exist, the catalog must copy the source's column types without loss,
and the schema must allow creating, selecting and dropping tables; Quollara
does not create them. The copy holds every column, and every row unless the
suite has a `where=`, which copies only the rows it selects. A check's own
`where=` and the failing-row limit do not reduce it. The source's own
guarantees apply while the copy is made, and Quollara does not claim one
consistent read across catalogs. The record's consistency is `working_copy`.
An interrupted process can leave `_quollara_read_*` tables behind, for an
administrator to drop once their runs are no longer active.

Only metadata, results and the failing rows you ask for reach Python, and the
checks never fall back to computing in Python. Files and data in memory cannot
run on `TrinoRuntime`. A unique `order_by` key gives the same failing rows on
every run; otherwise their order is fixed only within the run.

## Types and expressions

The runtime computes missing values and NaN the portable way, exact checked
addition, conditions, duplicates, strict patterns and dates, nested ROW and
ARRAY values, and aggregates with the same accuracy as every runtime. It
supports booleans, integers, REAL and DOUBLE, VARCHAR, VARBINARY, DECIMAL up to
precision 38, DATE, TIME without a time zone, and TIMESTAMP with or without a
time zone up to six fractional digits, and ROW and ARRAY of them. JSON is
read as [JSON](README.md#json-columns). CHAR, MAP, UUID, intervals, TIME WITH
TIME ZONE and finer time precision are
[types Quollara cannot read](README.md#columns-quollara-cannot-read): a check
that uses one is an `ERROR`, the others run, and failing rows leave such a
column out. A working copy
that would change a column's type is refused while reading. This integration
is tested on Trino 484.
