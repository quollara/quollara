# Snowflake tables

`qa.sources.Snowflake` checks Snowflake tables inside Snowflake, with
`SnowflakeRuntime`. The rows stay in Snowflake: only the checks' results and
the failing rows you ask for reach Python, and the queries run on your
warehouse. Install `quollara[snowflake]`.

<!-- skip: needs a Snowflake account -->
```python
import quollara as qa
from quollara.runtimes.snowflake import SnowflakeRuntime

warehouse = qa.sources.Snowflake("analytics")
suite = qa.Suite(
    "orders",
    dataset=warehouse.table("ORDERS", database="SALES", schema="RAW", order_by=["ID"]),
    checks=[qa.rules.NotNull("ID"), qa.rules.Between("AMOUNT", 0, None)],
)
result = qa.run(
    suite,
    runtime=SnowflakeRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

Names are as Snowflake keeps them: a table or column created without quotes
is kept in capitals, so it is `ORDERS` and `AMOUNT` here.

## Connecting

Quollara connects as the Snowflake CLI does, with a connection from
`~/.snowflake/connections.toml`: `qa.sources.Snowflake("analytics")` uses the
connection named `analytics`, and `qa.sources.Snowflake()` the default one.
The connection says the account, the user and how it logs in, such as a key
pair, and the warehouse, role, database and schema to use. A table in another
database or schema than the connection's is named with `database=` and
`schema=`. Quollara takes no password or key of its own, and records none.

For anything else, pass `connect=`, a function that returns a new
`snowflake.connector` connection for each run, with a warehouse; the run
closes it. `timeout=` limits each statement, 300 seconds by default.

The role needs `USAGE` on the warehouse, the database and the schema, and
`SELECT` on the table. Quollara only reads, and creates nothing.

## What a run reads

Snowflake keeps earlier versions of a table for its Time Travel retention
period, and a run reads through it. The run's first query counts the table's
rows, and every query after it reads the table as it was at that query, with
`AT(STATEMENT => ...)`, whatever is loaded meanwhile. Nothing is copied, and
other sessions are not blocked. The record's consistency is `time_travel`,
its data time is that first query's time, and its details keep the query's
ID.

A table needs a retention period of at least one day, which is Snowflake's
default; a view, or a table whose `DATA_RETENTION_TIME_IN_DAYS` is 0, has no
Time Travel, and the run says so instead of reading it. Check the table a
view reads. Use a unique `order_by` key to get the same failing rows on every
run.

A table that is not there, or that the role cannot see, is a finding when the
suite checks its delivery, as with `qa.delivery.Table()` or
`TablePartition(file_date=...)`, which reads only that day's rows; see
[checks on the delivery](../delivery.md).

## What it costs

Each run is a handful of queries: the catalog, the count that pins the
moment, one query for every check together, and one more for failing rows,
on your warehouse. Snowflake bills a warehouse by the second while it runs,
for at least a minute each time it starts, so many suites in one scheduled
job cost about as much as one.

## Types and expressions

Column types come from the table's declared schema. `NUMBER` without a scale
is read as a whole number, and with a scale as a decimal; `FLOAT`, text,
`BOOLEAN`, `BINARY`, `DATE`, `TIME` and the three timestamps (`TIMESTAMP_TZ`
and `TIMESTAMP_LTZ` as moments in UTC) are read exactly. Where a column can
hold a value its type in Quollara cannot, such as a whole number beyond
Int64 in a `NUMBER(38,0)`, or a time with digits beyond the microsecond, that
value makes its row invalid for the checks that read it, as an unreadable
value in a file does. `VARIANT`, `OBJECT` and `ARRAY` are read as
[JSON](README.md#json-columns). A column of another type, such as
`GEOGRAPHY`, is [one Quollara cannot read](README.md#columns-quollara-cannot-read):
the checks that read it are an `ERROR` that names the type, while the other
checks run.

Text is compared by its Unicode code points, whatever the column's collation.
Floats keep NaN and the infinities, which Snowflake orders as Quollara does.
Integer and decimal arithmetic is exact, and a result that does not fit its
type fails only its row.

The runtime computes missing values, comparisons, sets, ranges, conditions,
duplicates, arithmetic, text length, strict dates, counts, distinct counts,
extremes, means and regular expressions. A pattern means the same as on
every other runtime: Quollara writes it in Snowflake's own regex syntax.
Snowflake's `m` flag can only apply to a whole pattern, so a pattern that
turns it on for some of its `^` and `$` and not others is an `ERROR` there,
saying so.
