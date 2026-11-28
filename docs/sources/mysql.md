# MySQL

MySQL.table identifies a table or view for MySQLRuntime. A read-only
transaction supplies a consistent snapshot for InnoDB data. Use it to check a
live order feed and bring only measurements and selected failures back to
Python.

## Connection

Install `quollara[mysql]` for MySQL 8.0.17 or later. The integration tests use
8.4. Give the reader SELECT permission.

## Table and checks

Select the input and run the checks with its matching runtime.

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

## Read evidence

Inspect the source consistency and check errors before using a sample to
investigate an unsupported column.

Use the MySQL URL or settings from the client section of `~/.my.cnf`. Select
another database with `database=`. A `connect=` factory can open a fresh
PyMySQL connection. It owns its connection settings and login timeout. The run
closes it. The default timeout is 60 seconds for statements and for connections
the adapter opens itself.

The adapter checks that a base table uses InnoDB. It reads a view in the
transaction without verifying the storage engines of its base tables. Check the
view definition before relying on the InnoDB guarantee. The metadata lock holds
the table definition during the run. The record gives transaction consistency
and completion time. Use a unique ordering key for a repeatable sample.

## Types and expressions

Unsigned integers widen to the next signed width where one exists. TINYINT(1)
is an integer. BIGINT UNSIGNED, TIME, YEAR, ENUM, SET and BIT are
[unreadable](README.md#columns-quollara-cannot-read). The adapter reads
decimals through precision 38, binary, text, dates, DATETIME and TIMESTAMP (in
UTC). JSON permits presence checks. Text comparison includes trailing spaces
and compares Unicode code points. Exact arithmetic overflow makes its row
invalid. MySQL cannot represent NaN or infinity. A check that requires an
infinite result returns ERROR.
