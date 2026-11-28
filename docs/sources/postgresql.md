# PostgreSQL

PostgreSQL.table identifies a table or view for PostgreSQLRuntime. A read-only
repeatable-read transaction holds the read, including any samples. A team can
check a changing orders table and still inspect its declared column types when
the selection is empty.

## Connection

Install `quollara[postgres]` for PostgreSQL 16 or later. Grant SELECT on the
table and USAGE on its schema.

## Table and checks

Select the input and run the checks with its matching runtime.

<!-- skip: needs a PostgreSQL server and a table -->
```python
import quollara as qa
from quollara.runtimes.postgres import PostgreSQLRuntime

sales = qa.sources.PostgreSQL("postgresql://checks@db.internal/sales")
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", schema="public", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", 0, None)],
)
result = qa.run(
    suite,
    runtime=PostgreSQLRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

## Read evidence

Inspect the observed schema and each check outcome for fields the adapter
cannot compare.

Supply a libpq connection string or use its environment, service files and
password file. A `connect=` factory can return a fresh psycopg connection. The
adapter closes the connection. Its default timeout is 60 seconds per statement
and for its own login. A factory controls its connection setup. The table lock
permits concurrent row writes and prevents a conflicting truncate, rewrite or
drop during the read. The record carries transaction consistency and completion
time. PostgreSQL supplies no snapshot time. A unique ordering key makes a
bounded sample repeatable.

## Types and expressions

Supported types include Boolean, integers, floats, numeric(p,s) through
precision 38, text, varchar, UUID as text, bytea, date, time and timestamps.
JSON and JSONB permit presence checks. Captured JSONB uses PostgreSQL’s
normalized spelling. Arrays, enums, fixed-width character and unconstrained
numeric are [unreadable](README.md#columns-quollara-cannot-read). Text compares
by Unicode code point. NaN counts as missing by default. If the suite keeps NaN
present, it equals NaN and sorts above other numbers. Exact arithmetic overflow
makes its row invalid. A regular expression requiring a repeat above 255
returns ERROR.
