# PostgreSQL tables

`qa.sources.PostgreSQL` checks tables and views in PostgreSQL 16 or newer
inside the database, with `PostgreSQLRuntime`. The rows stay in PostgreSQL:
only the checks' results and the failing rows you ask for reach Python.
Install `quollara[postgres]`.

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

## Connecting

Quollara connects as `psql` does. The connection string, such as
`postgresql://checks@db.internal/sales`, says what it gives, and the rest
comes from the usual places: the `PGHOST`, `PGUSER`, `PGPASSWORD` and other
`PG*` environment variables, the password file `~/.pgpass`, and service
files. With no connection string at all, `qa.sources.PostgreSQL()` uses only
those. Keep the password out of your code; Quollara never records the
connection string, and never says it in an error.

For anything else, such as a secret manager or a connection pool of your own,
pass `connect=`, a function that returns a new `psycopg` connection for each
run; the run closes it. `timeout=` limits each statement, and connecting, to
60 seconds by default.

The user needs `SELECT` on the table and `USAGE` on its schema, nothing
more: Quollara only reads, and creates nothing.

## What a run reads

Each run reads its table inside one read-only `REPEATABLE READ` transaction,
from looking up the table's columns until its checks and any failing rows
are done. Every query of the run sees the table as it was when that
transaction began, whatever other sessions write meanwhile, and nothing is
copied. Other sessions are not blocked from writing; the run only keeps the
table from being dropped, emptied with `TRUNCATE` or rewritten while it
reads, since PostgreSQL would otherwise show a rewritten table as empty to an
older transaction. A session that tries waits until the run ends.

A view is read the same way, through the same transaction. The record's
consistency is `transaction`; PostgreSQL keeps no time for a transaction's
snapshot, so the record keeps when the read completed. Use a unique
`order_by` key to get the same failing rows on every run.

A table that is not there is a finding when the suite checks its delivery,
as with `qa.delivery.Table()` or `TablePartition(file_date=...)`, which
reads only that day's rows; see [checks on the delivery](../delivery.md).

## Types and expressions

Column types come from the table's declared schema, so an empty table and a
column with only missing values keep their types. Booleans, integers,
`real` and `double precision`, `numeric(p, s)` of up to 38 digits, `text`
and `varchar`, `uuid` (as text), `bytea`, `date`, `time`, and `timestamp`
with or without a time zone are read exactly. `json` and `jsonb` are read as
[JSON](README.md#json-columns); failing rows show `jsonb` as PostgreSQL
normalizes it, and `json` as it was written. A column of another type, such
as `numeric` without a precision, `character(n)`, an array or an enum, is
[one Quollara cannot read](README.md#columns-quollara-cannot-read): the
checks that read it are an `ERROR` that names the type, while the other
checks run.

Text is compared by its Unicode code points, whatever the database's
collation, so `"A"` and `"a"` differ and sort as the other runtimes sort
them. Floats keep NaN and the infinities: NaN equals NaN and is greater than
every other number, as everywhere in Quollara. Where PostgreSQL would stop
with an error, as for a float sum past the largest float or a product that
rounds to zero, the runtime gives the result the other runtimes give: an
infinity, or a zero. Integer and decimal arithmetic is exact, and a result
that does not fit its type fails only its row.

The runtime computes missing values, comparisons, sets, ranges, conditions,
duplicates, arithmetic, text length, strict dates, counts, distinct counts,
extremes, means and regular expressions. A pattern means the same as on
every other runtime: Quollara writes it in PostgreSQL's own regex syntax.
PostgreSQL repeats a part at most 255 times, so a pattern such as
`[0-9]{300}` is an `ERROR` there, saying so.
