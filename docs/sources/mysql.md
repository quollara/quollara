# MySQL tables

`qa.sources.MySQL` checks InnoDB tables and views in MySQL 8.0.17 or newer
inside the database, with `MySQLRuntime`; MySQL 8.4 is tested. The rows stay
in MySQL: only the checks' results and the failing rows you ask for reach
Python. Install `quollara[mysql]`.

<!-- skip: needs a MySQL server and a table -->
```python
import quollara as qa
from quollara.runtimes.mysql import MySQLRuntime

sales = qa.sources.MySQL("mysql://checks@db.internal/sales")
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", 0, None)],
)
result = qa.run(
    suite,
    runtime=MySQLRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

## Connecting

The URL, such as `mysql://checks@db.internal:3306/sales`, says what it gives,
and the rest comes from the `[client]` section of `~/.my.cnf`, as for the
`mysql` command, which is the place for the password. A table in another
database than the URL's is named with `database=`. Quollara never records
the URL, and never says it in an error.

For anything else, such as a secret manager or TLS settings of your own,
pass `connect=`, a function that returns a new `pymysql` connection for each
run; the run closes it. `timeout=` limits each statement, and connecting, to
60 seconds by default.

The user needs `SELECT` on the table, nothing more: Quollara only reads, and
creates nothing. MariaDB is not supported; its SQL differs from MySQL's.

## What a run reads

Each run reads its table inside one read-only transaction started with a
consistent snapshot, from looking up the table's columns until its checks and
any failing rows are done. Every query of the run sees the table as it was
when the transaction began, whatever other sessions write meanwhile, and
nothing is copied. The run holds MySQL's metadata lock on the table, so no
session can change its columns, empty it with `TRUNCATE` or drop it while the
run reads; one that tries waits until the run ends.

Only InnoDB tables keep such snapshots, so a table in another engine, such as
MyISAM, is refused, saying so. A view is read through the same transaction.
The record's consistency is `transaction`, and the record keeps when the read
completed. Use a unique `order_by` key to get the same failing rows on every
run.

A table that is not there is a finding when the suite checks its delivery,
as with `qa.delivery.Table()` or `TablePartition(file_date=...)`, which
reads only that day's rows; see [checks on the delivery](../delivery.md).

## Types and expressions

Column types come from the table's declared schema. Integers (an unsigned
one one size larger), `FLOAT` and `DOUBLE`, `DECIMAL` of up to 38 digits,
text of every kind, binary values, `DATE`, `DATETIME`, and `TIMESTAMP` (as a
moment in UTC) are read exactly. `JSON` is read as
[JSON](README.md#json-columns), and failing rows show it as MySQL writes it,
with its keys sorted. A column of another type, such as `BIGINT UNSIGNED`,
`TIME`, `YEAR`, `ENUM`, `SET` or `BIT`, is
[one Quollara cannot read](README.md#columns-quollara-cannot-read): the
checks that read it are an `ERROR` that names the type, while the other
checks run.
MySQL has no boolean type: a `TINYINT(1)` column is read as the integer it
holds.

Text is compared by its Unicode code points, whatever the column's collation,
so `"A"` and `"a"` differ, and trailing spaces count. Integer and decimal
arithmetic is exact, and a result that does not fit its type fails only its
row. MySQL's floats hold no NaN or infinity: a float result beyond the
largest float, or a check with an infinite value in it, is an `ERROR` on
MySQL, where other runtimes give an infinity.

The runtime computes missing values, comparisons, sets, ranges, conditions,
duplicates, arithmetic, text length, strict dates, counts, distinct counts,
extremes, means and regular expressions. A pattern means the same as on
every other runtime: Quollara writes it in MySQL's own regex syntax, so
that MySQL matches where the pattern does elsewhere.
